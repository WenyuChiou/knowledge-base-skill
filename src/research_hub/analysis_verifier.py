"""Deterministic Stage 4-6 empirical analysis, data, stats, run, and figure verifier."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research_hub.context_cli import _is_linked_or_escaped, _load_yaml_checked
from research_hub.run_provenance import _has_any_linked_ancestor, _is_linked_node

TOOL_VERSION = "analysis_verifier.v1"
_NONFINITE_STRINGS = frozenset({"nan", "inf", "-inf", "+inf", "infinity", "-infinity", "+infinity"})
_NULL_STRINGS = frozenset({"", "na", "n/a", "null", "none", "nil"})
_UNIT_INTERVAL_KEYS = frozenset({
    "p", "p_value", "pval", "p_adj", "padj", "q_value", "qval", "fdr",
    "auc", "roc_auc", "pr_auc", "accuracy", "acc", "precision", "recall",
    "f1", "f1_score", "sensitivity", "specificity", "prob", "probability",
    "rate", "proportion", "auc_roc", "auroc", "auprc",
})
_UPPER_ONE_KEYS = frozenset({"r2", "r_squared"})
_NONNEG_KEYS = frozenset({
    "sd", "std", "stdev", "se", "sem", "rmse", "mae", "mse", "variance", "var",
    "n", "sample_size", "n_total", "n_samples", "count",
})
_COUNT_KEYS = frozenset({"n", "sample_size", "n_total", "n_samples"})
_ID_CANDIDATES = ("id", "sample_id", "subject_id", "patient_id", "entity_id", "record_id", "row_id", "uid")
_SPLIT_CANDIDATES = ("split", "partition", "subset", "dataset_split")
_REMOTE_URL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_SPLIT_STEM_RE = re.compile(
    r"(?:^|[._-])(train|val|valid|validation|dev|test|holdout)(?:$|[._-])"
)
_EMBEDDED_FIGURE_SENTINELS = frozenset({
    "embedded-in-manuscript",
    "embedded-in-supporting-information",
    "embedded-in-presentation",
})
_KEY_VAL_PAIR_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9_]{0,31})\s*[:=]\s*([-+]?\d+(?:\.\d+)?)\b"
)


def _safe_under_root(candidate: str | Path, root: Path) -> tuple[Path | None, str | None]:
    raw = Path(candidate)
    if raw.is_absolute():
        target = raw
    else:
        target = root / raw
    if _is_linked_or_escaped(target, root):
        return None, "path escapes workspace or traverses symlink/junction"
    try:
        resolved = target.resolve()
        resolved.relative_to(root.resolve())
    except (OSError, ValueError):
        return None, "path escapes workspace root"
    return resolved, None


def _parse_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or stripped.lower() in _NULL_STRINGS:
            return None
        try:
            return float(stripped)
        except ValueError:
            return None
    return None


def _is_nonfinite_token(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, str):
        return value.strip().lower() in _NONFINITE_STRINGS
    return False


def _is_null_token(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in _NULL_STRINGS
    return False


def _make_finding(gate: str, severity: str, code: str, target: str, message: str) -> dict[str, str]:
    return {
        "gate": gate,
        "severity": severity,
        "code": code,
        "target": target,
        "message": message,
    }


def _discover_table_rows(path: Path) -> tuple[list[str], list[dict[str, Any]], str | None]:
    suffix = path.suffix.lower()
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return [], [], f"unreadable ({type(exc).__name__})"

    if suffix in {".csv", ".tsv"}:
        delim = "\t" if suffix == ".tsv" else ","
        lines = [ln for ln in raw.splitlines() if ln.strip()]
        if not lines:
            return [], [], "empty file"
        reader = csv.DictReader(raw.splitlines(), delimiter=delim)
        if not reader.fieldnames:
            return [], [], "missing header row"
        cols = [c.strip() for c in reader.fieldnames if c is not None]
        rows = [{(k or "").strip(): v for k, v in row.items()} for row in reader]
        return cols, rows, None

    if suffix == ".jsonl":
        rows = []
        for idx, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                return [], [], f"invalid JSONL at line {idx}: {exc.msg}"
            if not isinstance(obj, dict):
                return [], [], f"JSONL line {idx} must be an object"
            rows.append(obj)
        cols = list(dict.fromkeys(k for r in rows for k in r.keys()))
        return cols, rows, None

    if suffix == ".json":
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            return [], [], f"invalid JSON: {exc.msg}"
        if isinstance(obj, list):
            dict_rows = [r for r in obj if isinstance(r, dict)]
            if len(dict_rows) != len(obj):
                return [], [], "JSON array rows must be objects"
            cols = list(dict.fromkeys(k for r in dict_rows for k in r.keys()))
            return cols, dict_rows, None
        if isinstance(obj, dict):
            for key in ("rows", "records", "data", "items"):
                if isinstance(obj.get(key), list):
                    dict_rows = [r for r in obj[key] if isinstance(r, dict)]
                    cols = list(dict.fromkeys(k for r in dict_rows for k in r.keys()))
                    return cols, dict_rows, None
            return list(obj.keys()), [obj], None
        return [], [], "unsupported JSON root type"

    return [], [], f"unsupported dataset format ({suffix})"


def _collect_data_specs(
    root: Path,
    data_dict: dict[str, Any],
    explicit_data: list[Path] | None,
    findings: list[dict[str, str]],
) -> tuple[list[tuple[Path, dict[str, Any]]], set[Path]]:
    specs: list[tuple[Path, dict[str, Any]]] = []
    seen: set[Path] = set()

    def _add(raw_path: str | Path, meta: dict[str, Any]) -> None:
        rel_disp = str(raw_path)
        if _REMOTE_URL_RE.match(rel_disp):
            return
        safe_p, err = _safe_under_root(raw_path, root)
        if err or safe_p is None:
            findings.append(_make_finding("DATA", "FAIL", "DATA.PATH_ESCAPE", rel_disp, err or "unsafe path"))
            return
        if safe_p.is_dir():
            for pat in ("*.csv", "*.tsv", "*.jsonl", "*.json"):
                for child in sorted(safe_p.glob(pat)):
                    if child.is_file() and not _is_linked_or_escaped(child, root) and child not in seen:
                        seen.add(child)
                        specs.append((child, meta))
            return
        if not safe_p.exists() or not safe_p.is_file():
            findings.append(_make_finding("DATA", "FAIL", "DATA.MISSING_FILE", rel_disp, "declared dataset missing"))
            return
        if safe_p not in seen:
            seen.add(safe_p)
            specs.append((safe_p, meta))

    if explicit_data:
        for p in explicit_data:
            _add(p, {})
        return specs, seen

    for section_key in ("datasets", "files", "sources", "tables"):
        items = data_dict.get(section_key)
        if isinstance(items, list):
            for entry in items:
                if isinstance(entry, dict) and (entry.get("path") or entry.get("location")):
                    _add(str(entry.get("path") or entry.get("location")), entry)
                elif isinstance(entry, str):
                    _add(entry, {})
        elif isinstance(items, dict):
            for key, entry in items.items():
                if isinstance(entry, dict) and (entry.get("path") or entry.get("location")):
                    _add(str(entry.get("path") or entry.get("location")), entry)
                elif isinstance(entry, str):
                    _add(entry, {"name": str(key)})

    data_dir = root / "data"
    if data_dir.is_dir() and not _is_linked_or_escaped(data_dir, root):
        for pat in ("*.csv", "*.tsv", "*.jsonl", "*.json"):
            for child in sorted(data_dir.glob(pat)):
                if child.is_file():
                    _add(child.relative_to(root), {})
    return specs, seen


def _find_col(cols: list[str], preferred: str | None, fallbacks: tuple[str, ...]) -> str | None:
    lower_map = {c.lower(): c for c in cols}
    if preferred and preferred.lower() in lower_map:
        return lower_map[preferred.lower()]
    for cand in fallbacks:
        if cand in lower_map:
            return lower_map[cand]
    return None


def _check_data_gate(
    root: Path,
    data_dict: dict[str, Any],
    explicit_data: list[Path] | None,
) -> tuple[str, str, list[dict[str, str]], dict[str, Any]]:
    findings: list[dict[str, str]] = []
    specs, _ = _collect_data_specs(root, data_dict, explicit_data, findings)
    if not specs and not findings:
        return "SKIP", "no datasets declared or found under data/", findings, {"datasets": []}

    dataset_stats: list[dict[str, Any]] = []
    split_id_sets: dict[str, set[str]] = defaultdict(set)
    split_files_seen: list[tuple[str, Path]] = []

    for path, meta in specs:
        rel = str(path.relative_to(root)).replace("\\", "/")
        cols, rows, err = _discover_table_rows(path)
        if err:
            findings.append(_make_finding("DATA", "FAIL", "DATA.UNREADABLE", rel, err))
            continue
        if not rows:
            findings.append(_make_finding("DATA", "FAIL", "DATA.EMPTY_DATASET", rel, "0 data rows"))
            continue

        declared_n = meta.get("n_rows") or meta.get("rows") or meta.get("n")
        if isinstance(declared_n, int) and not isinstance(declared_n, bool) and declared_n >= 0 and len(rows) != declared_n:
            findings.append(
                _make_finding(
                    "DATA",
                    "FAIL",
                    "DATA.ROW_COUNT_MISMATCH",
                    rel,
                    f"actual {len(rows)} rows != declared {declared_n}",
                )
            )

        id_col = _find_col(cols, meta.get("id_column") or meta.get("primary_key"), _ID_CANDIDATES)
        split_col = _find_col(cols, meta.get("split_column"), _SPLIT_CANDIDATES)

        if id_col:
            seen_ids: list[str] = []
            for r in rows:
                val = r.get(id_col)
                if not _is_null_token(val):
                    seen_ids.append(str(val).strip())
            counts = Counter(seen_ids)
            dups = [k for k, c in counts.items() if c > 1]
            if split_col:
                split_groups: dict[str, set[str]] = defaultdict(set)
                same_split_dups = 0
                for r in rows:
                    iv = str(r.get(id_col, "")).strip()
                    sv = str(r.get(split_col, "")).strip().lower()
                    if not iv or not sv:
                        continue
                    if iv in split_groups[sv]:
                        same_split_dups += 1
                    split_groups[sv].add(iv)
                if same_split_dups:
                    findings.append(
                        _make_finding(
                            "DATA",
                            "FAIL",
                            "DATA.DUPLICATE_ID",
                            rel,
                            f"{same_split_dups} duplicate {id_col!r} inside same split",
                        )
                    )
                train_keys = {k for k in split_groups if "train" in k}
                eval_keys = {k for k in split_groups if any(tag in k for tag in ("val", "dev", "test", "holdout"))}
                for tk in train_keys:
                    for ek in eval_keys:
                        overlap = split_groups[tk] & split_groups[ek]
                        if overlap:
                            findings.append(
                                _make_finding(
                                    "DATA",
                                    "FAIL",
                                    "DATA.SPLIT_LEAKAGE",
                                    rel,
                                    f"{len(overlap)} shared {id_col} across {tk} & {ek}",
                                )
                            )
            else:
                if dups:
                    findings.append(
                        _make_finding(
                            "DATA",
                            "FAIL",
                            "DATA.DUPLICATE_ID",
                            rel,
                            f"{len(dups)} duplicate {id_col!r} value(s)",
                        )
                    )
                stem_m = _SPLIT_STEM_RE.search(path.stem.lower())
                if stem_m:
                    tok = stem_m.group(1)
                    bucket = "train" if tok == "train" else ("val" if tok in {"val", "valid", "validation", "dev"} else "test")
                    split_id_sets[bucket].update(seen_ids)
                    split_files_seen.append((bucket, path))

        typed_numeric = set()
        for col_spec in meta.get("columns", []) if isinstance(meta.get("columns"), list) else []:
            if isinstance(col_spec, dict) and str(col_spec.get("type", "")).lower() in {"float", "int", "integer", "number", "numeric"}:
                if col_spec.get("name"):
                    typed_numeric.add(str(col_spec["name"]))

        for col in cols:
            vals = [r.get(col) for r in rows]
            nonfinite_cnt = sum(1 for v in vals if _is_nonfinite_token(v))
            if nonfinite_cnt and (col in typed_numeric or nonfinite_cnt < len(vals)):
                findings.append(
                    _make_finding(
                        "DATA",
                        "FAIL",
                        "DATA.NONFINITE_VALUES",
                        f"{rel}:{col}",
                        f"{nonfinite_cnt} NaN/Inf value(s) in column {col!r}",
                    )
                )
            non_null = [str(v).strip() for v in vals if not _is_null_token(v)]
            if not non_null:
                findings.append(
                    _make_finding("DATA", "WARN", "DATA.ALL_NULL_COLUMN", f"{rel}:{col}", f"column {col!r} is 100% null")
                )
            elif len(rows) >= 3 and len(set(non_null)) == 1 and col not in {split_col, id_col}:
                findings.append(
                    _make_finding("DATA", "WARN", "DATA.CONSTANT_COLUMN", f"{rel}:{col}", f"column {col!r} has zero variance")
                )

        dataset_stats.append({"path": rel, "rows": len(rows), "cols": len(cols), "mtime": path.stat().st_mtime})

    for b1, b2 in (("train", "val"), ("train", "test"), ("val", "test")):
        cross_overlap = split_id_sets.get(b1, set()) & split_id_sets.get(b2, set())
        if cross_overlap and any(b == b1 for b, _ in split_files_seen) and any(b == b2 for b, _ in split_files_seen):
            findings.append(
                _make_finding(
                    "DATA",
                    "FAIL",
                    "DATA.SPLIT_LEAKAGE",
                    "data/*",
                    f"{len(cross_overlap)} shared ID(s) across {b1} & {b2} split files",
                )
            )

    status = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else ("WARN" if findings else "PASS")
    if findings:
        summary = findings[0]["message"]
    else:
        total_rows = sum(d["rows"] for d in dataset_stats)
        summary = f"{len(dataset_stats)} dataset(s) verified ({total_rows} rows)"
    return status, summary, findings, {"datasets": dataset_stats}


def _walk_numeric_nodes(obj: Any, prefix: str, sink: list[tuple[str, dict[str, Any]]]) -> None:
    if isinstance(obj, dict):
        sink.append((prefix, obj))
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                _walk_numeric_nodes(v, f"{prefix}.{k}" if prefix else str(k), sink)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            if isinstance(item, (dict, list)):
                _walk_numeric_nodes(item, f"{prefix}[{idx}]", sink)


def _check_stats_gate(
    root: Path,
    exp_matrix: dict[str, Any],
    data_dict: dict[str, Any],
    data_ctx: dict[str, Any],
    explicit_results: list[Path] | None,
) -> tuple[str, str, list[dict[str, str]], dict[str, list[float]]]:
    findings: list[dict[str, str]] = []
    result_files: list[Path] = []
    seen: set[Path] = set()
    flat_metrics: dict[str, list[float]] = defaultdict(list)

    def _add_res(raw_path: str | Path) -> None:
        safe_p, err = _safe_under_root(raw_path, root)
        if err or safe_p is None:
            findings.append(_make_finding("STATS", "FAIL", "STATS.PATH_ESCAPE", str(raw_path), err or "unsafe path"))
            return
        if not safe_p.exists() or not safe_p.is_file():
            findings.append(_make_finding("STATS", "FAIL", "STATS.MISSING_FILE", str(raw_path), "result file missing"))
            return
        if safe_p not in seen:
            seen.add(safe_p)
            result_files.append(safe_p)

    if explicit_results:
        for p in explicit_results:
            _add_res(p)
    else:
        for exp in exp_matrix.get("experiments", []) if isinstance(exp_matrix.get("experiments"), list) else []:
            if isinstance(exp, dict):
                for key in ("output_path", "result_path", "metrics_path"):
                    if exp.get(key):
                        _add_res(str(exp[key]))
                for item in exp.get("outputs", []) if isinstance(exp.get("outputs"), list) else []:
                    if isinstance(item, str) and item.lower().endswith((".json", ".csv", ".tsv")):
                        _add_res(item)
        res_dir = root / "results"
        if res_dir.is_dir() and not _is_linked_or_escaped(res_dir, root):
            for pat in ("*.json", "*.csv", "*.tsv"):
                for child in sorted(res_dir.glob(pat)):
                    if child.is_file():
                        _add_res(child.relative_to(root))

    sources: list[tuple[str, Any]] = []
    for rp in result_files:
        rel = str(rp.relative_to(root)).replace("\\", "/")
        if rp.suffix.lower() == ".json":
            try:
                loaded = json.loads(rp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                findings.append(_make_finding("STATS", "FAIL", "STATS.UNREADABLE", rel, f"invalid JSON ({exc})"))
                continue
            sources.append((rel, loaded))
        else:
            _cols, rows, err = _discover_table_rows(rp)
            if err:
                findings.append(_make_finding("STATS", "FAIL", "STATS.UNREADABLE", rel, err))
                continue
            sources.append((rel, rows))

    exp_list = exp_matrix.get("experiments")
    if isinstance(exp_list, list) and exp_list:
        stat_hint_keys = _UNIT_INTERVAL_KEYS | _UPPER_ONE_KEYS | _NONNEG_KEYS | {
            "metrics", "results", "ci_low", "ci_lower", "ci_high", "ci_upper", "estimate", "mean", "effect_size",
        }
        exp_nodes: list[tuple[str, dict[str, Any]]] = []
        _walk_numeric_nodes(exp_list, "", exp_nodes)
        if any(str(k).lower() in stat_hint_keys for _p, node in exp_nodes for k in node.keys()):
            sources.append((".research/experiment_matrix.yml", exp_list))

    if not sources and not findings:
        return "SKIP", "no result files or experiment metrics found", findings, flat_metrics

    declared_n: int | None = None
    n_total_raw = data_dict.get("n_total")
    if isinstance(n_total_raw, int) and not isinstance(n_total_raw, bool):
        declared_n = int(n_total_raw)
    elif len(data_ctx.get("datasets", [])) == 1:
        declared_n = int(data_ctx["datasets"][0]["rows"])

    pvals_found = 0
    has_uncertainty_note = False
    has_mult_adj = False
    checked_nodes = 0

    for src_label, payload in sources:
        nodes: list[tuple[str, dict[str, Any]]] = []
        _walk_numeric_nodes(payload, "", nodes)
        for sub_path, d in nodes:
            checked_nodes += 1
            loc = f"{src_label}:{sub_path}" if sub_path else src_label
            lower_keys = {str(k).lower(): k for k in d.keys()}

            for lk, orig_k in lower_keys.items():
                val = d[orig_k]
                if _is_nonfinite_token(val):
                    findings.append(
                        _make_finding("STATS", "FAIL", "STATS.NONFINITE_METRIC", f"{loc}.{orig_k}", f"non-finite value {val!r}")
                    )
                    continue
                fval = _parse_float(val)
                if fval is None:
                    continue
                flat_metrics[lk].append(fval)
                if lk in _UNIT_INTERVAL_KEYS:
                    if not (0.0 <= fval <= 1.0):
                        findings.append(
                            _make_finding("STATS", "FAIL", "STATS.OUT_OF_RANGE", f"{loc}.{orig_k}", f"{orig_k}={fval} outside [0, 1]")
                        )
                    if lk in {"p", "p_value", "pval"}:
                        pvals_found += 1
                    if lk in {"p_adj", "padj", "q_value", "qval", "fdr"}:
                        has_mult_adj = True
                elif lk in _UPPER_ONE_KEYS and fval > 1.0:
                    findings.append(
                        _make_finding("STATS", "FAIL", "STATS.OUT_OF_RANGE", f"{loc}.{orig_k}", f"{orig_k}={fval} > 1.0")
                    )
                if lk in _NONNEG_KEYS and fval < 0.0:
                    findings.append(
                        _make_finding("STATS", "FAIL", "STATS.NEGATIVE_SCALE", f"{loc}.{orig_k}", f"{orig_k}={fval} < 0")
                    )
                if lk in _COUNT_KEYS and declared_n is not None and fval > declared_n:
                    findings.append(
                        _make_finding(
                            "STATS",
                            "FAIL",
                            "STATS.SAMPLE_SIZE_MISMATCH",
                            f"{loc}.{orig_k}",
                            f"reported {orig_k}={int(fval)} exceeds dataset N={declared_n}",
                        )
                    )

            ci_low = _parse_float(d.get(lower_keys.get("ci_low", "") or lower_keys.get("ci_lower", "")))
            ci_high = _parse_float(d.get(lower_keys.get("ci_high", "") or lower_keys.get("ci_upper", "")))
            if ci_low is not None or ci_high is not None:
                has_uncertainty_note = True
            if any(k in lower_keys for k in ("sd", "std", "se", "sem", "ci", "effect_size", "cohens_d")):
                has_uncertainty_note = True
            if "correction" in lower_keys or "multiplicity" in lower_keys or "adjusted" in lower_keys:
                has_mult_adj = True

            if ci_low is not None and ci_high is not None:
                est = None
                for ek in ("estimate", "mean", "point", "value", "effect", "auc", "score"):
                    if ek in lower_keys:
                        est = _parse_float(d[lower_keys[ek]])
                        if est is not None:
                            break
                if ci_low > ci_high or (est is not None and (est < ci_low or est > ci_high)):
                    findings.append(
                        _make_finding(
                            "STATS",
                            "FAIL",
                            "STATS.CI_BOUNDS",
                            loc,
                            f"invalid CI [{ci_low}, {ci_high}]" + (f" around {est}" if est is not None else ""),
                        )
                    )

    if pvals_found > 0 and not has_uncertainty_note:
        findings.append(
            _make_finding(
                "STATS",
                "WARN",
                "STATS.MISSING_UNCERTAINTY",
                sources[0][0],
                "p-value reported without CI, SE/SD, or effect size",
            )
        )
    if pvals_found >= 2 and not has_mult_adj:
        findings.append(
            _make_finding(
                "STATS",
                "WARN",
                "STATS.UNADJUSTED_MULTIPLICITY",
                sources[0][0],
                f"{pvals_found} p-values with no multiplicity adjustment field",
            )
        )

    status = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else ("WARN" if findings else "PASS")
    summary = findings[0]["message"] if findings else f"{len(result_files)} result file(s) & {checked_nodes} metric node(s) verified"
    return status, summary, findings, flat_metrics


def _check_runs_gate(
    root: Path,
    exp_matrix: dict[str, Any],
    claims_data: dict[str, Any],
    data_ctx: dict[str, Any],
) -> tuple[str, str, list[dict[str, str]]]:
    findings: list[dict[str, str]] = []
    experiments = exp_matrix.get("experiments") if isinstance(exp_matrix.get("experiments"), list) else []
    claims = claims_data.get("claims") if isinstance(claims_data.get("claims"), list) else []
    runs_dir = root / ".research" / "runs"
    run_files = sorted(runs_dir.glob("*.json")) if runs_dir.is_dir() and not _is_linked_or_escaped(runs_dir, root) else []

    if not experiments and not claims and not run_files:
        return "SKIP", "no experiment_matrix, run receipts, or claims found", findings

    newest_data_mtime = max((d["mtime"] for d in data_ctx.get("datasets", [])), default=None)
    checked = 0

    for exp in experiments:
        if not isinstance(exp, dict):
            continue
        eid = str(exp.get("id") or exp.get("name") or "exp")
        status_str = str(exp.get("status") or "").strip().lower()
        checked += 1
        if status_str in {"complete", "completed", "done", "verified"}:
            out_items: list[str] = []
            for key in ("output_path", "result_path", "metrics_path"):
                if exp.get(key):
                    out_items.append(str(exp[key]))
            if isinstance(exp.get("outputs"), list):
                out_items.extend(str(x) for x in exp["outputs"] if x)
            if not out_items:
                findings.append(_make_finding("RUNS", "WARN", "RUNS.NO_DECLARED_OUTPUT", f".research/experiment_matrix.yml:{eid}", f"{eid} marked completed without output paths"))
            for item in out_items:
                safe_p, err = _safe_under_root(item, root)
                if err or safe_p is None:
                    findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", item, err or "unsafe path"))
                elif not safe_p.exists() or safe_p.stat().st_size == 0:
                    findings.append(_make_finding("RUNS", "FAIL", "RUNS.MISSING_OUTPUT", item, f"{eid} output missing or 0 bytes"))
                elif newest_data_mtime and safe_p.stat().st_mtime + 2.0 < newest_data_mtime:
                    findings.append(_make_finding("RUNS", "WARN", "RUNS.STALE_OUTPUT", item, f"{eid} output older than dataset"))
            if "seed" not in exp and "random_seed" not in exp:
                findings.append(_make_finding("RUNS", "WARN", "RUNS.MISSING_SEED", f".research/experiment_matrix.yml:{eid}", f"{eid} missing `seed` provenance"))

    for cl in claims:
        if not isinstance(cl, dict):
            continue
        cid = str(cl.get("id") or "claim")
        ev_type = str(cl.get("evidence_type") or "").strip()
        c_status = str(cl.get("status") or "").strip()
        ev_arts = cl.get("evidence_artifacts") if isinstance(cl.get("evidence_artifacts"), list) else []
        if c_status == "supported" and ev_type in {"dataset_output", "run_receipt"}:
            checked += 1
            for art in ev_arts:
                art_path = art.get("path") if isinstance(art, dict) else art
                if not art_path:
                    continue
                safe_p, err = _safe_under_root(str(art_path), root)
                if err or safe_p is None:
                    findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", f"{cid}:{art_path}", err or "unsafe path"))
                elif not safe_p.exists() or safe_p.stat().st_size == 0:
                    findings.append(_make_finding("RUNS", "FAIL", "RUNS.MISSING_OUTPUT", str(art_path), f"claim {cid} artifact missing or empty"))

    for rf in run_files:
        checked += 1
        if _is_linked_or_escaped(rf, root):
            findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", rf.name, "run receipt path escapes workspace or traverses symlink/junction"))
            continue
        try:
            receipt = json.loads(rf.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(_make_finding("RUNS", "FAIL", "RUNS.CORRUPT_RECEIPT", rf.name, str(exc)))
            continue
        for out in receipt.get("outputs", []) if isinstance(receipt.get("outputs"), list) else []:
            rel = out.get("path") if isinstance(out, dict) else out
            if not rel:
                continue
            safe_p, err = _safe_under_root(str(rel), root)
            if err or safe_p is None:
                findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", str(rel), err or "unsafe path"))
            elif not safe_p.exists() or safe_p.stat().st_size == 0:
                findings.append(_make_finding("RUNS", "FAIL", "RUNS.MISSING_OUTPUT", str(rel), f"receipt {rf.name} output missing/empty"))

    status = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else ("WARN" if findings else "PASS")
    summary = findings[0]["message"] if findings else f"{checked} run/claim provenance record(s) verified"
    return status, summary, findings


def _check_figures_gate(
    root: Path,
    figures_data: dict[str, Any],
    claims_data: dict[str, Any],
    flat_metrics: dict[str, list[float]],
) -> tuple[str, str, list[dict[str, str]]]:
    findings: list[dict[str, str]] = []
    figures = figures_data.get("figures") if isinstance(figures_data.get("figures"), list) else []
    tables = figures_data.get("tables") if isinstance(figures_data.get("tables"), list) else []
    entries = figures + tables
    claims = claims_data.get("claims") if isinstance(claims_data.get("claims"), list) else []
    claim_ids = {str(c.get("id")) for c in claims if isinstance(c, dict) and c.get("id")}

    if not entries:
        fig_dir = root / "figures"
        if fig_dir.is_dir() and not _is_linked_or_escaped(fig_dir, root):
            raw_files = [p for p in sorted(fig_dir.iterdir()) if p.is_file()]
            if raw_files:
                findings.append(
                    _make_finding("FIGURES", "WARN", "FIGURES.UNINDEXED_ASSETS", "figures/", f"{len(raw_files)} asset(s) present without .paper/figures.yml index")
                )
                return "WARN", findings[0]["message"], findings
        return "SKIP", "no .paper/figures.yml or figures/ assets found", findings

    seen_ids: set[str] = set()
    for fig in entries:
        if not isinstance(fig, dict):
            continue
        fid = str(fig.get("id") or "fig")
        if fid in seen_ids:
            findings.append(_make_finding("FIGURES", "FAIL", "FIGURES.DUPLICATE_ID", f".paper/figures.yml:{fid}", f"duplicate figure/table id {fid!r}"))
        seen_ids.add(fid)

        fpath = fig.get("file") or fig.get("path")
        if fpath:
            f_str = str(fpath).strip()
            check_target = str(fig.get("document_path") or "") if f_str in _EMBEDDED_FIGURE_SENTINELS else f_str
            if check_target:
                safe_p, err = _safe_under_root(check_target, root)
                if err or safe_p is None:
                    findings.append(_make_finding("FIGURES", "FAIL", "FIGURES.PATH_ESCAPE", f"{fid}:{check_target}", err or "unsafe path"))
                elif not safe_p.exists() or safe_p.stat().st_size == 0:
                    findings.append(_make_finding("FIGURES", "FAIL", "FIGURES.MISSING_ASSET", check_target, f"asset {fid} missing or 0 bytes"))

        if claim_ids:
            for cid in fig.get("supports_claims", []) if isinstance(fig.get("supports_claims"), list) else []:
                if str(cid) not in claim_ids:
                    findings.append(
                        _make_finding("FIGURES", "FAIL", "FIGURES.ORPHAN_CLAIM_LINK", f".paper/figures.yml:{fid}", f"supports unknown claim {cid!r}")
                    )

        kn = str(fig.get("key_numbers") or "")
        for m in _KEY_VAL_PAIR_RE.finditer(kn):
            metric_key = m.group(1).lower()
            fig_val = _parse_float(m.group(2))
            if fig_val is not None and metric_key in flat_metrics and flat_metrics[metric_key]:
                candidates = flat_metrics[metric_key]
                if not any(abs(fig_val - rv) <= max(1e-4, abs(rv) * 1e-3) for rv in candidates):
                    findings.append(
                        _make_finding(
                            "FIGURES",
                            "FAIL",
                            "FIGURES.NUMBER_MISMATCH",
                            f".paper/figures.yml:{fid}",
                            f"{metric_key}={fig_val} disagrees with recorded result value(s) {candidates}",
                        )
                    )

    status = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else ("WARN" if findings else "PASS")
    summary = findings[0]["message"] if findings else f"{len(entries)} figure/table asset(s) verified"
    return status, summary, findings


def verify_analysis(
    project_root: Path,
    *,
    data_paths: list[Path] | None = None,
    result_paths: list[Path] | None = None,
    strict: bool = False,
    write_report: Path | None = None,
) -> dict[str, Any]:
    """Run all 4 deterministic Stage 4-6 empirical verification gates on a project."""
    root = project_root
    if _is_linked_or_escaped(root, root) or not root.exists() or not root.is_dir():
        return {
            "schema_version": TOOL_VERSION,
            "ok": False,
            "verdict": "FAIL",
            "project_root": str(project_root),
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "counts": {"fail": 1, "warn": 0, "skip": 3, "pass": 0},
            "gates": {g: {"status": "FAIL" if g == "DATA" else "SKIP", "summary": "invalid project root"} for g in ("DATA", "STATS", "RUNS", "FIGURES")},
            "findings": [_make_finding("DATA", "FAIL", "DATA.INVALID_ROOT", str(project_root), "project root missing or unsafe")],
        }

    all_findings: list[dict[str, str]] = []
    yamls: dict[str, dict[str, Any]] = {}
    for label, rel in (
        ("data_dict", Path(".research") / "data_dictionary.yml"),
        ("exp_matrix", Path(".research") / "experiment_matrix.yml"),
        ("claims", Path(".paper") / "claims.yml"),
        ("figures", Path(".paper") / "figures.yml"),
    ):
        cand = root / rel
        if _is_linked_or_escaped(cand, root):
            all_findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", str(rel), "metadata path traverses symlink/junction"))
            yamls[label] = {}
            continue
        loaded, err = _load_yaml_checked(cand)
        if err:
            all_findings.append(_make_finding("RUNS", "FAIL", "RUNS.INVALID_YAML", str(rel), err))
            yamls[label] = {}
        else:
            yamls[label] = loaded or {}

    d_stat, d_sum, d_find, d_ctx = _check_data_gate(root, yamls["data_dict"], data_paths)
    s_stat, s_sum, s_find, flat_metrics = _check_stats_gate(root, yamls["exp_matrix"], yamls["data_dict"], d_ctx, result_paths)
    r_stat, r_sum, r_find = _check_runs_gate(root, yamls["exp_matrix"], yamls["claims"], d_ctx)
    f_stat, f_sum, f_find = _check_figures_gate(root, yamls["figures"], yamls["claims"], flat_metrics)

    findings = all_findings + d_find + s_find + r_find + f_find
    fail_n = sum(1 for f in findings if f["severity"] == "FAIL")
    warn_n = sum(1 for f in findings if f["severity"] == "WARN")
    gates = {
        "DATA": {"status": d_stat, "summary": d_sum},
        "STATS": {"status": s_stat, "summary": s_sum},
        "RUNS": {"status": r_stat, "summary": r_sum},
        "FIGURES": {"status": f_stat, "summary": f_sum},
    }
    pass_n = sum(1 for g in gates.values() if g["status"] == "PASS")
    skip_n = sum(1 for g in gates.values() if g["status"] == "SKIP")
    ok = (fail_n == 0) and (not strict or warn_n == 0)
    verdict = "FAIL" if fail_n > 0 else ("WARN" if warn_n > 0 else "PASS")

    report: dict[str, Any] = {
        "schema_version": TOOL_VERSION,
        "ok": ok,
        "verdict": verdict,
        "project_root": str(root),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "counts": {"fail": fail_n, "warn": warn_n, "pass": pass_n, "skip": skip_n},
        "gates": gates,
        "findings": findings,
    }

    if write_report is not None:
        dest = write_report if write_report.is_absolute() else (root / write_report)
        if (
            _has_any_linked_ancestor(dest)
            or _is_linked_node(dest)
            or _is_linked_or_escaped(dest, root)
        ):
            report["write_error"] = "Refused unsafe or escaped write-report destination"
            report["ok"] = False
            report["verdict"] = "FAIL"
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_p = tempfile.mkstemp(prefix=".analysis_audit.", suffix=".tmp", dir=str(dest.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                if _has_any_linked_ancestor(dest) or _is_linked_node(dest):
                    raise OSError("Linked report destination")
                os.replace(tmp_p, dest)
                report["report_path"] = str(dest)
            except OSError as exc:
                Path(tmp_p).unlink(missing_ok=True)
                report["write_error"] = f"Unable to write report: {type(exc).__name__}"
                report["ok"] = False
                report["verdict"] = "FAIL"

    return report


def format_human_report(report: dict[str, Any], *, max_findings: int = 8) -> str:
    """Format a compact <=20-line terminal summary for quick user scanning."""
    c = report["counts"]
    lines = [
        f"[check-analysis] VERDICT: {report['verdict']} ({c['fail']} fail, {c['warn']} warn) - root: {report['project_root']}",
        "GATE     STATUS  SUMMARY",
    ]
    for gate_name in ("DATA", "STATS", "RUNS", "FIGURES"):
        info = report["gates"][gate_name]
        lines.append(f"{gate_name:<8} {info['status']:<7} {info['summary'][:90]}")

    ordered = sorted(report["findings"], key=lambda x: (0 if x["severity"] == "FAIL" else 1, x["gate"], x["code"]))
    if ordered:
        lines.append("FINDINGS:")
        for item in ordered[:max_findings]:
            lines.append(f"  [{item['severity']}] {item['code']}  {item['target']} - {item['message']}")
        extra = len(ordered) - max_findings
        if extra > 0:
            lines.append(f"  ... +{extra} more finding(s); re-run with --json for full details.")

    if report.get("report_path"):
        lines.append(f"Report: {report['report_path']}")
    if report.get("write_error"):
        lines.append(f"[WARN] {report['write_error']}")
    lines.append(
        f"Next: fix {c['fail']} FAIL item(s), then re-run `research-hub context check-analysis`."
        if c["fail"]
        else ("Next: review WARN item(s) or run with --strict." if c["warn"] else "Next: ready for Stage 6-7 synthesis (`paper-memory-builder`).")
    )
    return "\n".join(lines[:20])


def _resolve_root(args: argparse.Namespace, cfg: Any) -> Path:
    explicit = getattr(args, "project", None) or getattr(args, "vault", None)
    if explicit:
        return Path(explicit).expanduser()
    if cfg is not None and getattr(cfg, "research_hub_dir", None):
        return Path(cfg.research_hub_dir).parent
    return Path.cwd()


def context_check_analysis(args: argparse.Namespace, cfg: Any) -> int:
    """CLI handler for `research-hub context check-analysis` and standalone `research-hub-check-analysis`."""
    root = _resolve_root(args, cfg)
    data_list = [Path(p) for p in (getattr(args, "data", None) or [])]
    res_list = [Path(p) for p in (getattr(args, "results", None) or [])]
    write_p = Path(args.write_report) if getattr(args, "write_report", None) else None

    for p in data_list + res_list:
        resolved = p if p.is_absolute() else (root / p)
        if not resolved.exists():
            print(f"[check-analysis] ERROR: explicit path does not exist: {p}", file=sys.stderr)
            return 2

    report = verify_analysis(
        root,
        data_paths=data_list or None,
        result_paths=res_list or None,
        strict=bool(getattr(args, "strict", False)),
        write_report=write_p,
    )
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_human_report(report))
    if report.get("write_error"):
        return 1
    return 0 if report.get("ok") else 1


def cli_check_analysis(argv: list[str] | None = None) -> int:
    """Standalone CLI entry point `research-hub-check-analysis`."""
    parser = argparse.ArgumentParser(
        prog="research-hub-check-analysis",
        description="Verify Stage 4-6 data integrity, statistical bounds, run provenance, and figure assets.",
    )
    parser.add_argument("--project", "--vault", dest="project", default=None, help="Project root (default: cwd or hub parent)")
    parser.add_argument("--data", nargs="*", default=None, help="Explicit dataset files (.csv/.tsv/.json/.jsonl)")
    parser.add_argument("--results", nargs="*", default=None, help="Explicit result files (.json/.csv/.tsv)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    parser.add_argument("--write-report", default=None, help="Write JSON report atomically inside workspace")
    parser.add_argument("--strict", action="store_true", help="Fail on WARN as well as FAIL")
    args = parser.parse_args(argv)
    return context_check_analysis(args, None)


if __name__ == "__main__":
    raise SystemExit(cli_check_analysis())
