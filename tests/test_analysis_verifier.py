"""Tests for Stage 4-6 empirical verifier (`research_hub.analysis_verifier`)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from research_hub.analysis_verifier import (
    format_human_report,
    verify_analysis,
)


def _build_valid_project(root: Path) -> None:
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "results").mkdir(parents=True, exist_ok=True)
    (root / "figures").mkdir(parents=True, exist_ok=True)
    (root / ".research" / "runs").mkdir(parents=True, exist_ok=True)
    (root / ".paper").mkdir(parents=True, exist_ok=True)

    (root / "data" / "splits.csv").write_text(
        "id,split,outcome,age\n"
        "S01,train,0.41,32\n"
        "S02,train,0.55,45\n"
        "S03,train,0.62,28\n"
        "S04,test,0.48,51\n"
        "S05,test,0.73,39\n",
        encoding="utf-8",
    )
    time.sleep(0.02)
    (root / "results" / "main.json").write_text(
        json.dumps(
            {
                "n": 5,
                "metrics": {
                    "auc": 0.84,
                    "ci_low": 0.78,
                    "ci_high": 0.90,
                    "p_value": 0.012,
                    "p_adj": 0.024,
                },
            }
        ),
        encoding="utf-8",
    )
    (root / "figures" / "fig1_roc.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    main_sha = hashlib.sha256((root / "results" / "main.json").read_bytes()).hexdigest()
    (root / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps({"run_id": "exp_01", "outputs": [{"path": "results/main.json", "sha256": main_sha}]}),
        encoding="utf-8",
    )
    (root / ".research" / "data_dictionary.yml").write_text(
        "datasets:\n  - path: data/splits.csv\n    id_column: id\n    split_column: split\n    n_rows: 5\n",
        encoding="utf-8",
    )
    (root / ".research" / "experiment_matrix.yml").write_text(
        "experiments:\n"
        "  - id: exp_01\n"
        "    status: completed\n"
        "    seed: 42\n"
        "    output_path: results/main.json\n",
        encoding="utf-8",
    )
    (root / ".paper" / "claims.yml").write_text(
        "claims:\n"
        "  - id: C1\n"
        "    status: supported\n"
        "    evidence_type: dataset_output\n"
        "    evidence_artifacts:\n"
        "      - path: results/main.json\n",
        encoding="utf-8",
    )
    (root / ".paper" / "figures.yml").write_text(
        "figures:\n"
        "  - id: F1\n"
        "    file: figures/fig1_roc.png\n"
        "    supports_claims: [C1]\n"
        '    key_numbers: "AUC=0.84, p_value=0.012"\n',
        encoding="utf-8",
    )


def test_clean_project_passes_all_four_gates(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    report = verify_analysis(tmp_path, strict=True)
    assert report["ok"] is True
    assert report["verdict"] == "PASS"
    assert report["counts"] == {"fail": 0, "warn": 0, "pass": 4, "skip": 0}
    text = format_human_report(report)
    assert len(text.splitlines()) <= 20
    assert "VERDICT: PASS" in text


def test_empty_project_skips_cleanly(tmp_path: Path) -> None:
    report = verify_analysis(tmp_path)
    assert report["ok"] is True
    assert report["counts"]["skip"] == 4


def test_split_id_leakage_within_table_fails(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / "data" / "splits.csv").write_text(
        "id,split,outcome,age\n"
        "S01,train,0.41,32\n"
        "S02,train,0.55,45\n"
        "S01,test,0.48,32\n"
        "S04,test,0.73,39\n"
        "S05,test,0.61,40\n",
        encoding="utf-8",
    )
    report = verify_analysis(tmp_path)
    assert report["ok"] is False
    assert report["gates"]["DATA"]["status"] == "FAIL"
    assert any(f["code"] == "DATA.SPLIT_LEAKAGE" for f in report["findings"])


def test_cross_file_split_leakage_fails(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "train.csv").write_text("id,x\nA1,1\nA2,2\n", encoding="utf-8")
    (tmp_path / "data" / "test.csv").write_text("id,x\nA2,3\nA3,4\n", encoding="utf-8")
    report = verify_analysis(tmp_path)
    assert report["gates"]["DATA"]["status"] == "FAIL"
    assert any(f["code"] == "DATA.SPLIT_LEAKAGE" for f in report["findings"])


def test_duplicate_primary_key_and_nonfinite_values_fail(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "cohort.csv").write_text(
        "id,score\nP1,0.5\nP1,NaN\nP2,0.8\n", encoding="utf-8"
    )
    report = verify_analysis(tmp_path)
    codes = {f["code"] for f in report["findings"]}
    assert "DATA.DUPLICATE_ID" in codes
    assert "DATA.NONFINITE_VALUES" in codes
    assert report["gates"]["DATA"]["status"] == "FAIL"


def test_inverted_ci_bad_probability_and_n_mismatch_fail(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / "results" / "main.json").write_text(
        json.dumps(
            {
                "n": 99,
                "metrics": {
                    "auc": 0.79,
                    "ci_low": 0.85,
                    "ci_high": 0.75,
                    "p_value": 1.4,
                    "sd": -0.2,
                },
            }
        ),
        encoding="utf-8",
    )
    report = verify_analysis(tmp_path)
    codes = {f["code"] for f in report["findings"]}
    assert "STATS.OUT_OF_RANGE" in codes
    assert "STATS.NEGATIVE_SCALE" in codes
    assert "STATS.CI_BOUNDS" in codes
    assert "STATS.SAMPLE_SIZE_MISMATCH" in codes


def test_multiple_pvalues_and_missing_seed_emit_warnings_caught_by_strict(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / "results" / "main.json").write_text(
        json.dumps({"n": 5, "tests": [{"p_value": 0.01}, {"p_value": 0.04}]}),
        encoding="utf-8",
    )
    main_sha = hashlib.sha256((tmp_path / "results" / "main.json").read_bytes()).hexdigest()
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps({"run_id": "exp_01", "outputs": [{"path": "results/main.json", "sha256": main_sha}]}),
        encoding="utf-8",
    )
    (tmp_path / ".research" / "experiment_matrix.yml").write_text(
        "experiments:\n  - id: exp_01\n    status: completed\n    output_path: results/main.json\n",
        encoding="utf-8",
    )
    (tmp_path / ".paper" / "figures.yml").write_text("figures: []\n", encoding="utf-8")

    relaxed = verify_analysis(tmp_path, strict=False)
    assert relaxed["ok"] is True
    assert relaxed["verdict"] == "WARN"
    codes = {f["code"] for f in relaxed["findings"]}
    assert {"STATS.MISSING_UNCERTAINTY", "STATS.UNADJUSTED_MULTIPLICITY", "RUNS.MISSING_SEED"} <= codes

    strict_rep = verify_analysis(tmp_path, strict=True)
    assert strict_rep["ok"] is False


def test_missing_output_and_path_traversal_fail(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / ".paper" / "claims.yml").write_text(
        "claims:\n"
        "  - id: C1\n"
        "    status: supported\n"
        "    evidence_type: dataset_output\n"
        "    evidence_artifacts:\n"
        "      - path: ../outside_secret.json\n"
        "      - path: results/does_not_exist.json\n",
        encoding="utf-8",
    )
    report = verify_analysis(tmp_path)
    codes = {f["code"] for f in report["findings"]}
    assert "RUNS.PATH_ESCAPE" in codes
    assert "RUNS.MISSING_OUTPUT" in codes


def test_stale_output_warns_when_older_than_dataset(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    old_t = time.time() - 3600
    os.utime(tmp_path / "results" / "main.json", (old_t, old_t))
    report = verify_analysis(tmp_path)
    assert any(f["code"] == "RUNS.STALE_OUTPUT" for f in report["findings"])


def test_figure_zero_bytes_orphan_claim_and_number_mismatch_fail(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / "figures" / "fig1_roc.png").write_bytes(b"")
    (tmp_path / ".paper" / "figures.yml").write_text(
        "figures:\n"
        "  - id: F1\n"
        "    file: figures/fig1_roc.png\n"
        "    supports_claims: [C1, C999]\n"
        '    key_numbers: "AUC=0.95"\n',
        encoding="utf-8",
    )
    report = verify_analysis(tmp_path)
    codes = {f["code"] for f in report["findings"]}
    assert {"FIGURES.MISSING_ASSET", "FIGURES.ORPHAN_CLAIM_LINK", "FIGURES.NUMBER_MISMATCH"} <= codes


def test_write_report_writes_json_atomically_and_rejects_escape(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    out = tmp_path / ".research" / "analysis_audit.json"
    rep = verify_analysis(tmp_path, write_report=out)
    assert rep["ok"] is True
    assert out.is_file()
    parsed = json.loads(out.read_text(encoding="utf-8"))
    assert parsed["schema_version"] == "analysis_verifier.v1"

    escaped = verify_analysis(tmp_path, write_report=Path("../escape.json"))
    assert escaped["ok"] is False
    assert "write_error" in escaped


def test_cli_context_check_analysis_and_standalone_binary(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from research_hub.cli_entry import main; raise SystemExit(main())",
            "context",
            "check-analysis",
            "--project",
            str(tmp_path),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    payload = json.loads(proc.stdout)
    assert payload["verdict"] == "PASS"

    # Inject bug -> exit 1 and readable <=20-line human output
    (tmp_path / "results" / "main.json").write_text(json.dumps({"n": 5, "metrics": {"auc": 1.3}}), encoding="utf-8")
    proc_fail = subprocess.run(
        [sys.executable, "-m", "research_hub.analysis_verifier", "--project", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_fail.returncode == 1
    assert len(proc_fail.stdout.splitlines()) <= 20
    assert "STATS.OUT_OF_RANGE" in proc_fail.stdout


def test_malformed_yaml_and_corrupt_result_json_fail_loud(tmp_path: Path) -> None:
    (tmp_path / ".research").mkdir()
    (tmp_path / "results").mkdir()
    (tmp_path / ".research" / "experiment_matrix.yml").write_text("experiments: [unclosed\n", encoding="utf-8")
    (tmp_path / "results" / "bad.json").write_text("{not json", encoding="utf-8")
    report = verify_analysis(tmp_path)
    codes = {f["code"] for f in report["findings"]}
    assert "RUNS.INVALID_YAML" in codes
    assert "STATS.UNREADABLE" in codes


def test_cli_explicit_missing_path_returns_exit_2(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "research_hub.analysis_verifier", "--project", str(tmp_path), "--data", "missing.csv"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2


def test_canonical_complete_status_runs_checks_and_empty_skeleton_skips(tmp_path: Path) -> None:
    (tmp_path / ".research").mkdir()
    (tmp_path / ".paper").mkdir()
    (tmp_path / ".research" / "experiment_matrix.yml").write_text("experiments: []\n", encoding="utf-8")
    (tmp_path / ".paper" / "figures.yml").write_text("figures: []\n", encoding="utf-8")
    empty_rep = verify_analysis(tmp_path)
    assert empty_rep["gates"]["STATS"]["status"] == "SKIP"
    assert empty_rep["gates"]["FIGURES"]["status"] == "SKIP"

    (tmp_path / ".research" / "experiment_matrix.yml").write_text(
        "experiments:\n  - id: exp_canonical\n    status: complete\n    seed: 1\n    output_path: results/missing.json\n",
        encoding="utf-8",
    )
    comp_rep = verify_analysis(tmp_path)
    assert comp_rep["ok"] is False
    assert any(f["code"] == "RUNS.MISSING_OUTPUT" for f in comp_rep["findings"])


def test_multimodel_flat_metrics_and_embedded_figure_sentinel(tmp_path: Path) -> None:
    (tmp_path / "results").mkdir()
    (tmp_path / ".paper").mkdir()
    (tmp_path / "manuscript.docx").write_bytes(b"PK\x03\x04dummy")
    (tmp_path / "results" / "a_baseline.json").write_text(json.dumps({"auc": 0.71}), encoding="utf-8")
    (tmp_path / "results" / "b_proposed.json").write_text(json.dumps({"auc": 0.89}), encoding="utf-8")
    (tmp_path / ".paper" / "figures.yml").write_text(
        "figures:\n"
        "  - id: F_BASE\n"
        "    file: embedded-in-manuscript\n"
        "    document_path: manuscript.docx\n"
        '    key_numbers: "auc=0.71"\n'
        "  - id: F_PROP\n"
        "    file: embedded-in-manuscript\n"
        "    document_path: manuscript.docx\n"
        '    key_numbers: "auc=0.89"\n',
        encoding="utf-8",
    )
    rep = verify_analysis(tmp_path)
    assert rep["ok"] is True
    assert rep["gates"]["FIGURES"]["status"] == "PASS"


def test_location_remote_url_and_split_stem_token_boundaries(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / ".research").mkdir()
    (tmp_path / "data" / "interval.csv").write_text("id,x\nI1,1\nI2,2\n", encoding="utf-8")
    (tmp_path / "data" / "study_val.csv").write_text("id,x\nV1,1\nV2,2\n", encoding="utf-8")
    (tmp_path / "data" / "study_test.csv").write_text("id,x\nV2,3\nT1,4\n", encoding="utf-8")
    (tmp_path / ".research" / "data_dictionary.yml").write_text(
        "datasets:\n"
        "  - location: https://example.org/public.csv\n"
        "  - location: data/interval.csv\n"
        "    n_rows: 2\n",
        encoding="utf-8",
    )
    rep = verify_analysis(tmp_path)
    codes = [f["code"] for f in rep["findings"]]
    assert "DATA.PATH_ESCAPE" not in codes
    assert any(f["code"] == "DATA.SPLIT_LEAKAGE" and "val & test" in f["message"] for f in rep["findings"])


def test_escaped_run_receipt_output_emits_runs_path_escape(tmp_path: Path) -> None:
    (tmp_path / ".research" / "runs").mkdir(parents=True)
    (tmp_path / ".research" / "runs" / "r1.json").write_text(
        json.dumps({"outputs": [{"path": "../secret.json"}]}), encoding="utf-8"
    )
    rep = verify_analysis(tmp_path)
    assert any(f["code"] == "RUNS.PATH_ESCAPE" for f in rep["findings"])


def test_relative_dot_project_and_scientific_notation_and_source_artifact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / "results" / "main.json").write_text(
        json.dumps({"n": 5, "metrics": {"auc": 0.84, "p_value": 1.2e-5, "p_adj": 2.4e-5, "ci_low": 0.78, "ci_high": 0.9}}),
        encoding="utf-8",
    )
    main_sha = hashlib.sha256((tmp_path / "results" / "main.json").read_bytes()).hexdigest()
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps({"run_id": "exp_01", "outputs": [{"path": "results/main.json", "sha256": main_sha}]}),
        encoding="utf-8",
    )
    (tmp_path / ".paper" / "figures.yml").write_text(
        "figures:\n"
        "  - id: F1\n"
        "    file: figures/fig1_roc.png\n"
        "    source_artifact: results/main.json\n"
        '    key_numbers: ["AUC=0.84", "p_value=1.2e-5"]\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    rep = verify_analysis(Path("."), strict=True)
    assert rep["ok"] is True
    assert rep["verdict"] == "PASS"


def test_all_skip_returns_skip_verdict_and_strict_false(tmp_path: Path) -> None:
    rep_loose = verify_analysis(tmp_path, strict=False)
    assert rep_loose["verdict"] == "SKIP"
    assert rep_loose["ok"] is True
    rep_strict = verify_analysis(tmp_path, strict=True)
    assert rep_strict["verdict"] == "SKIP"
    assert rep_strict["ok"] is False


def test_run_receipt_sha256_mismatch_fails_runs_gate(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps({"run_id": "exp_01", "outputs": [{"path": "results/main.json", "sha256": "0" * 64}]}),
        encoding="utf-8",
    )
    rep = verify_analysis(tmp_path)
    assert rep["ok"] is False
    assert any(f["code"] == "RUNS.DIGEST_MISMATCH" for f in rep["findings"])


def test_project_scoped_claims_and_runs_are_discovered(tmp_path: Path) -> None:
    proj = tmp_path / ".research" / "projects" / "study-a"
    (proj / ".paper").mkdir(parents=True)
    (proj / "runs").mkdir(parents=True)
    (proj / "runs" / "r1.json").write_text(
        json.dumps({"run_id": "r1", "outputs": [{"path": "results/missing.json"}]}),
        encoding="utf-8",
    )
    (proj / ".paper" / "claims.yml").write_text(
        "claims:\n  - id: C_PROJ\n    status: supported\n    evidence_type: dataset_output\n",
        encoding="utf-8",
    )
    rep = verify_analysis(tmp_path)
    assert rep["ok"] is False
    assert any("C_PROJ" in f["target"] or "results/missing.json" in f["target"] for f in rep["findings"])


def test_cohort_split_isolation_and_all_nonfinite_column(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "cohort_a_train.csv").write_text("id,score\nX1,1.0\nX2,NaN\n", encoding="utf-8")
    (tmp_path / "data" / "cohort_b_test.csv").write_text("id,score\nX1,Inf\n", encoding="utf-8")
    rep = verify_analysis(tmp_path)
    codes = {f["code"] for f in rep["findings"]}
    assert "DATA.SPLIT_LEAKAGE" not in codes
    assert "DATA.NONFINITE_VALUES" in codes


def test_write_report_refuses_directories_manifests_and_protected_dirs(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / ".research" / "project_manifest.yml").write_text("project_name: x\n", encoding="utf-8")
    (tmp_path / ".research" / "design_brief.md").write_text("# Brief\n", encoding="utf-8")
    proj = tmp_path / ".research" / "projects" / "study-a"
    (proj / ".paper").mkdir(parents=True)
    (proj / "runs").mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "manuscript.docx").write_bytes(b"PK\x03\x04dummy")
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "claim_ev.txt").write_text("evidence", encoding="utf-8")
    (proj / ".paper" / "claims.yml").write_text(
        "claims:\n"
        "  - id: CP1\n"
        "    status: supported\n"
        "    evidence_type: dataset_output\n"
        "    evidence_artifacts:\n"
        "      - path: artifacts/claim_ev.txt\n",
        encoding="utf-8",
    )
    (proj / ".paper" / "figures.yml").write_text(
        "figures:\n"
        "  - id: FP1\n"
        "    file: embedded-in-manuscript\n"
        "    document_path: docs/manuscript.docx\n",
        encoding="utf-8",
    )

    (tmp_path / "reports").mkdir()
    blocked = [
        Path("data"),
        Path("reports"),
        Path(".paper/claims.yml"),
        Path(".paper/new_audit.json"),
        Path(".research/projects/study-a/.paper/audit.json"),
        Path(".research/runs/exp_01.json"),
        Path(".research/runs/audit.json"),
        Path(".research/projects/study-a/runs/audit.json"),
        Path("figures/fig1_roc.png"),
        Path("figures/audit.json"),
        Path(".research/data_dictionary.yml"),
        Path(".research/experiment_matrix.yml"),
        Path(".research/project_manifest.yml"),
        Path(".research/design_brief.md"),
        Path(".research/projects/study-a/data_dictionary.yml"),
        Path(".research/projects/study-a/experiment_matrix.yml"),
        Path(".research/projects/study-a/project_manifest.yml"),
        Path(".research/projects/study-a/design_brief.md"),
        Path("data/splits.csv"),
        Path("results/main.json"),
        Path("artifacts/claim_ev.txt"),
        Path("docs/manuscript.docx"),
    ]
    for dest in blocked:
        rep = verify_analysis(tmp_path, write_report=dest)
        assert rep["ok"] is False, f"expected refusal for {dest}"
        assert "write_error" in rep, f"missing write_error for {dest}"

    for allowed in (Path(".research/analysis_audit.json"), Path("reports/audit.json")):
        rep_ok = verify_analysis(tmp_path, strict=True, write_report=allowed)
        assert rep_ok["ok"] is True, f"expected allowed write for {allowed}: {rep_ok.get('write_error')}"
        assert (tmp_path / allowed).is_file()


def test_receipt_provenance_status_inputs_outputs_and_strict_digests(tmp_path: Path) -> None:
    _build_valid_project(tmp_path)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "train.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / ".research" / "design_brief.md").write_text("# Brief\n", encoding="utf-8")

    # 1. Empty dict {} and dict without provenance fields -> CORRUPT_RECEIPT
    (tmp_path / ".research" / "runs" / "empty.json").write_text("{}", encoding="utf-8")
    (tmp_path / ".research" / "runs" / "noprov.json").write_text(json.dumps({"note": "only"}), encoding="utf-8")
    # 2. execution without status -> CORRUPT_RECEIPT
    (tmp_path / ".research" / "runs" / "nostat.json").write_text(
        json.dumps({"run_id": "nostat", "execution": {"script_path": "scripts/train.py"}}), encoding="utf-8"
    )
    # 3. Non-complete execution.status and top-level status -> INCOMPLETE_RUN
    for bad_st in ("failed", "abandoned", "cancelled", "started", "unknown", ""):
        (tmp_path / ".research" / "runs" / f"st_{bad_st or 'blank'}.json").write_text(
            json.dumps({"run_id": "r", "execution": {"status": bad_st}, "outputs": [{"path": "results/main.json"}]}),
            encoding="utf-8",
        )
    (tmp_path / ".research" / "runs" / "top_bad.json").write_text(
        json.dumps({"run_id": "top", "status": "failed", "outputs": [{"path": "results/main.json"}]}),
        encoding="utf-8",
    )
    # 4. Non-list inputs -> CORRUPT_RECEIPT
    (tmp_path / ".research" / "runs" / "bad_inputs.json").write_text(
        json.dumps({"run_id": "bi", "inputs": "data/splits.csv"}), encoding="utf-8"
    )

    rep = verify_analysis(tmp_path)
    codes = {f["code"] for f in rep["findings"]}
    assert "RUNS.CORRUPT_RECEIPT" in codes
    assert "RUNS.INCOMPLETE_RUN" in codes
    assert sum(1 for f in rep["findings"] if f["code"] == "RUNS.INCOMPLETE_RUN") == 7

    # Clean up corrupt/incomplete receipts and test inputs/script/brief/outputs checks
    for p in (tmp_path / ".research" / "runs").glob("*.json"):
        if p.name != "exp_01.json":
            p.unlink()

    main_sha = hashlib.sha256((tmp_path / "results" / "main.json").read_bytes()).hexdigest()
    splits_sha = hashlib.sha256((tmp_path / "data" / "splits.csv").read_bytes()).hexdigest()

    # Unhashed input & unhashed output & no declared output -> WARN (fails --strict)
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps(
            {
                "run_id": "exp_01",
                "execution": {"status": "completed"},
                "inputs": [{"path": "data/splits.csv"}],
                "outputs": [{"path": "results/main.json"}],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".research" / "runs" / "no_out.json").write_text(
        json.dumps({"run_id": "no_out", "execution": {"status": "completed"}, "outputs": []}),
        encoding="utf-8",
    )
    rep_warn = verify_analysis(tmp_path, strict=False)
    assert rep_warn["ok"] is True
    warn_codes = {f["code"] for f in rep_warn["findings"]}
    assert {"RUNS.UNHASHED_INPUT", "RUNS.UNHASHED_OUTPUT", "RUNS.NO_DECLARED_OUTPUT"} <= warn_codes
    assert verify_analysis(tmp_path, strict=True)["ok"] is False

    # Input escape, missing input, input digest mismatch, script/brief mismatch, directory output
    (tmp_path / ".research" / "runs" / "no_out.json").unlink()
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps(
            {
                "run_id": "exp_01",
                "execution": {
                    "status": "completed",
                    "script_path": "scripts/train.py",
                    "script_sha256": "a" * 64,
                },
                "design_revision": {
                    "brief_path": ".research/design_brief.md",
                    "brief_sha256": "b" * 64,
                },
                "inputs": [
                    {"path": "../secret.csv"},
                    {"path": "data/missing.csv"},
                    {"path": "data/splits.csv", "sha256": "c" * 64},
                    {"path": "data/splits.csv", "sha256": splits_sha},
                ],
                "outputs": [
                    {"path": "results", "sha256": main_sha},
                    {"path": "results/main.json", "sha256": main_sha},
                ],
            }
        ),
        encoding="utf-8",
    )
    rep_fail = verify_analysis(tmp_path)
    fail_codes = {f["code"] for f in rep_fail["findings"]}
    assert {"RUNS.PATH_ESCAPE", "RUNS.MISSING_INPUT", "RUNS.INPUT_DIGEST_MISMATCH", "RUNS.MISSING_OUTPUT"} <= fail_codes
    assert sum(1 for f in rep_fail["findings"] if f["code"] == "RUNS.INPUT_DIGEST_MISMATCH") == 3

    # Directory in exp_matrix outputs & claim evidence_artifacts -> MISSING_OUTPUT (no crash)
    (tmp_path / ".research" / "experiment_matrix.yml").write_text(
        "experiments:\n  - id: exp_01\n    status: completed\n    seed: 1\n    output_path: results\n",
        encoding="utf-8",
    )
    (tmp_path / ".paper" / "claims.yml").write_text(
        "claims:\n  - id: C1\n    status: supported\n    evidence_type: dataset_output\n    evidence_artifacts:\n      - path: results\n",
        encoding="utf-8",
    )
    rep_dirs = verify_analysis(tmp_path)
    assert sum(1 for f in rep_dirs["findings"] if f["code"] == "RUNS.MISSING_OUTPUT") >= 3


def test_figures_scope_isolation_multiline_csv_and_wrapped_json_validation(tmp_path: Path) -> None:
    # 1. Cross-scope claim isolation & per-scope figure IDs
    (tmp_path / "figures").mkdir()
    (tmp_path / "figures" / "f1.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    (tmp_path / ".paper").mkdir()
    (tmp_path / ".paper" / "figures.yml").write_text(
        "figures:\n  - id: F1\n    file: figures/f1.png\n    supports_claims: [C_PROJ]\n",
        encoding="utf-8",
    )
    proj = tmp_path / ".research" / "projects" / "study-a"
    (proj / ".paper").mkdir(parents=True)
    (proj / ".paper" / "claims.yml").write_text(
        "claims:\n  - id: C_PROJ\n    status: supported\n    evidence_type: conceptual_mapping\n",
        encoding="utf-8",
    )
    (proj / ".paper" / "figures.yml").write_text(
        "figures:\n  - id: F1\n    file: figures/f1.png\n    supports_claims: [C_PROJ]\n",
        encoding="utf-8",
    )
    rep_scope = verify_analysis(tmp_path)
    assert any(
        f["code"] == "FIGURES.ORPHAN_CLAIM_LINK" and ".paper/figures.yml:F1" in f["target"]
        for f in rep_scope["findings"]
    )
    assert not any(f["code"] == "FIGURES.DUPLICATE_ID" for f in rep_scope["findings"])

    # Directory as figure asset -> MISSING_ASSET
    (proj / ".paper" / "figures.yml").write_text(
        "figures:\n  - id: F_DIR\n    file: figures\n", encoding="utf-8"
    )
    rep_fig_dir = verify_analysis(tmp_path)
    assert any(f["code"] == "FIGURES.MISSING_ASSET" and f["target"] == "figures" for f in rep_fig_dir["findings"])

    # 2. Multiline CSV header/target sanitization keeps report <= 20 lines
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "multi.csv").write_text(
        '"id","col\nwith\nmany\nlines"\n"1",""\n"2",""\n',
        encoding="utf-8",
    )
    # 3. Wrapped JSON dict with non-object list element -> DATA.UNREADABLE
    (tmp_path / "data" / "wrapped.json").write_text(
        json.dumps({"rows": [{"id": "1"}, "not-an-object"]}), encoding="utf-8"
    )
    rep_tbl = verify_analysis(tmp_path)
    assert any(
        f["code"] == "DATA.UNREADABLE" and "JSON array rows must be objects" in f["message"]
        for f in rep_tbl["findings"]
    )
    text = format_human_report(rep_tbl)
    assert len(text.splitlines()) <= 20
    assert all("\n" not in f["target"] and "\n" not in f["message"] for f in rep_tbl["findings"])


def test_cli_context_check_analysis_does_not_mkdir_or_chmod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import research_hub.cli as cli_mod
    import research_hub.config as cfg_mod

    _build_valid_project(tmp_path)
    mkdir_calls: list[Path] = []
    chmod_calls: list[Path] = []

    orig_mkdir = Path.mkdir

    def _spy_mkdir(self: Path, *args, **kwargs):
        mkdir_calls.append(self)
        return orig_mkdir(self, *args, **kwargs)

    def _spy_chmod(path: Path, mode: int = 0o600):
        chmod_calls.append(Path(path))

    monkeypatch.setattr(Path, "mkdir", _spy_mkdir)
    monkeypatch.setattr(cfg_mod, "chmod_sensitive", _spy_chmod)
    monkeypatch.setenv("HOME", str(tmp_path / "fake_home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "fake_home"))
    monkeypatch.delenv("RESEARCH_HUB_CONFIG", raising=False)

    # 1. Explicit --project
    rc1 = cli_mod.main(["context", "check-analysis", "--project", str(tmp_path), "--json"])
    assert rc1 == 0
    assert mkdir_calls == []
    assert chmod_calls == []

    # 2. Implicit cwd (no config file exists)
    monkeypatch.setattr(cfg_mod, "_resolve_config_path", lambda: None)
    monkeypatch.chdir(tmp_path)
    rc2 = cli_mod.main(["context", "check-analysis", "--json"])
    assert rc2 == 0
    assert mkdir_calls == []
    assert chmod_calls == []

    # 3. Implicit with existing config file (read-only lookup, still zero mkdir/chmod)
    cfg_dir = tmp_path / "fake_home" / ".claude" / "skills" / "knowledge-base"
    orig_mkdir(cfg_dir, parents=True, exist_ok=True)
    cfg_file = cfg_dir / "config.json"
    cfg_file.write_text(json.dumps({"knowledge_base": {"root": str(tmp_path)}}), encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "_resolve_config_path", lambda: cfg_file)
    monkeypatch.setenv("RESEARCH_HUB_ALLOW_EXTERNAL_ROOT", "1")
    other_dir = tmp_path / "elsewhere"
    orig_mkdir(other_dir)
    monkeypatch.chdir(other_dir)
    mkdir_calls.clear()

    rc3 = cli_mod.main(["context", "check-analysis", "--json"])
    assert rc3 == 0
    assert mkdir_calls == []
    assert chmod_calls == []


def test_write_report_protects_complete_evidence_inventory_under_selection_filters(tmp_path: Path) -> None:
    import research_hub.cli as cli_mod

    _build_valid_project(tmp_path)
    (tmp_path / "data" / "other.csv").write_text(
        "id,split,outcome,age\n"
        "O01,train,0.40,30\n"
        "O02,train,0.50,35\n"
        "O03,train,0.60,40\n"
        "O04,test,0.70,45\n"
        "O05,test,0.80,50\n",
        encoding="utf-8",
    )
    (tmp_path / "data" / "harvey").mkdir(parents=True)
    (tmp_path / "data" / "harvey" / "grid.csv").write_text("id,val\nH1,1.0\n", encoding="utf-8")
    (tmp_path / "results" / "other.json").write_text(
        json.dumps(
            {
                "n": 5,
                "metrics": {
                    "auc": 0.84,
                    "ci_low": 0.78,
                    "ci_high": 0.90,
                    "p_value": 0.012,
                    "p_adj": 0.024,
                },
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "measurements.csv").write_text("id,val\nM1,1.0\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "train.py").write_text("print('train')\n", encoding="utf-8")
    (tmp_path / "scripts" / "eval.py").write_text("print('eval')\n", encoding="utf-8")
    (tmp_path / "scripts" / "entry.py").write_text("print('entry')\n", encoding="utf-8")
    (tmp_path / "scripts" / "run_baseline.py").write_text("print('baseline')\n", encoding="utf-8")
    (tmp_path / "scripts" / "proc.py").write_text("print('proc')\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "custom_brief.md").write_text("# Custom Design Brief\n", encoding="utf-8")
    (tmp_path / "ext").mkdir()
    (tmp_path / "ext" / "cohort.csv").write_text("id,x\nE1,1\n", encoding="utf-8")
    (tmp_path / "ext" / "schema_ds.csv").write_text("id,x\nD1,1\n", encoding="utf-8")
    (tmp_path / "tables").mkdir()
    (tmp_path / "tables" / "t1.tex").write_text("\\begin{tabular}{ll}\\end{tabular}\n", encoding="utf-8")
    (tmp_path / "outputs").mkdir()
    (tmp_path / "outputs" / "planned.json").write_text(json.dumps({"planned": True}), encoding="utf-8")
    (tmp_path / "summary").mkdir()
    (tmp_path / "summary" / "fig1_source.json").write_text(json.dumps({"auc": 0.84}), encoding="utf-8")
    (tmp_path / "checkpoints").mkdir()
    (tmp_path / "checkpoints" / "model.bin").write_bytes(b"CKPT-BIN-V1")
    (tmp_path / "results" / "model.bin").write_bytes(b"RES-BIN-V1")
    (tmp_path / ".research" / "run_log.md").write_text("# Run log\n", encoding="utf-8")
    (tmp_path / ".research" / "workflow_state.yml").write_text("stage: 5\n", encoding="utf-8")
    (tmp_path / ".research" / "workspace.sqlite3").write_bytes(b"SQLITE-DUMMY")

    def _sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    (tmp_path / ".research" / "data_dictionary.yml").write_text(
        "datasets:\n"
        "  - id: primary-splits\n"
        "    path: data/splits.csv\n"
        "  - id: other-splits\n"
        "    path: data/other.csv\n"
        "  - id: harvey-dir\n"
        "    source: FEMA\n"
        "    location: data/harvey/\n",
        encoding="utf-8",
    )
    (tmp_path / ".research" / "experiment_matrix.yml").write_text(
        "experiments:\n"
        "  - id: exp_01\n"
        "    status: completed\n"
        "    seed: 42\n"
        "    output_path: results/main.json\n"
        "  - id: exp_02_planned\n"
        "    status: planned\n"
        "    seed: 7\n"
        "    script_path: scripts/eval.py\n"
        "    output_path: outputs/planned.json\n"
        "  - id: exp_03_future_dir\n"
        "    status: planned\n"
        "    seed: 9\n"
        "    outputs:\n"
        "      - outputs/E1/\n"
        "      - outputs/glob_*.json\n",
        encoding="utf-8",
    )
    (tmp_path / ".research" / "project_manifest.yml").write_text(
        "project_name: complete-guard\n"
        "research_area: ML\n"
        "research_question: Does selection bypass overwrite guard?\n"
        "current_stage: experiments\n"
        "datasets:\n"
        "  canonical_cohort: ext/schema_ds.csv\n"
        "entrypoints:\n"
        '  baseline_run: "python scripts/run_baseline.py --eval"\n'
        "data_sources:\n"
        "  - ext/cohort.csv\n"
        "main_entrypoints:\n"
        '  - "python scripts/entry.py --fast"\n'
        "important_outputs:\n"
        "  - tables/t1.tex\n"
        'last_updated: "2026-12-16"\n',
        encoding="utf-8",
    )
    (tmp_path / ".paper" / "figures.yml").write_text(
        "figures:\n"
        "  - id: F1\n"
        "    file: figures/fig1_roc.png\n"
        "    source_artifact: summary/fig1_source.json\n"
        '    key_numbers: "auc=0.84"\n',
        encoding="utf-8",
    )
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps(
            {
                "run_id": "exp_01",
                "execution": {
                    "status": "completed",
                    "script_path": "scripts/train.py",
                    "script_sha256": _sha(tmp_path / "scripts" / "train.py"),
                    "command_or_procedure": "python scripts/proc.py --strict",
                },
                "design_revision": {
                    "brief_path": "docs/custom_brief.md",
                    "brief_sha256": _sha(tmp_path / "docs" / "custom_brief.md"),
                },
                "inputs": [
                    {"path": "data/splits.csv", "sha256": _sha(tmp_path / "data" / "splits.csv")},
                    {"path": "raw/measurements.csv", "sha256": _sha(tmp_path / "raw" / "measurements.csv")},
                ],
                "outputs": [
                    {"path": "results/main.json", "sha256": _sha(tmp_path / "results" / "main.json")},
                    {"path": "results/model.bin", "sha256": _sha(tmp_path / "results" / "model.bin")},
                    {"path": "checkpoints/model.bin", "sha256": _sha(tmp_path / "checkpoints" / "model.bin")},
                ],
            }
        ),
        encoding="utf-8",
    )

    blocked = [
        Path("data/splits.csv"),
        Path("results/main.json"),
        Path("raw/measurements.csv"),
        Path("results/model.bin"),
        Path("checkpoints/model.bin"),
        Path("scripts/train.py"),
        Path("scripts/proc.py"),
        Path("docs/custom_brief.md"),
        Path("outputs/planned.json"),
        Path("scripts/eval.py"),
        Path("ext/cohort.csv"),
        Path("ext/schema_ds.csv"),
        Path("scripts/entry.py"),
        Path("scripts/run_baseline.py"),
        Path("tables/t1.tex"),
        Path("summary/fig1_source.json"),
        Path(".research/run_log.md"),
        Path(".research/workflow_state.yml"),
        Path(".research/workspace.sqlite3"),
    ]
    for dest in blocked:
        orig_bytes = (tmp_path / dest).read_bytes()
        rep = verify_analysis(
            tmp_path,
            data_paths=[tmp_path / "data" / "other.csv"],
            result_paths=[tmp_path / "results" / "other.json"],
            strict=True,
            write_report=dest,
        )
        assert rep["ok"] is False, f"expected refusal for {dest}"
        assert "Refused overwriting" in rep.get("write_error", ""), f"unexpected write_error for {dest}: {rep}"
        assert (tmp_path / dest).read_bytes() == orig_bytes, f"file modified on API refusal: {dest}"

        rc = cli_mod.main(
            [
                "context",
                "check-analysis",
                "--project",
                str(tmp_path),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                "--write-report",
                str(dest),
                "--json",
            ]
        )
        assert rc == 1, f"expected CLI exit 1 for {dest}"
        assert (tmp_path / dest).read_bytes() == orig_bytes, f"file modified on CLI refusal: {dest}"

    # Declared/reserved directories (existing, uncreated trailing-slash, globs, results/, data/) and trailing-slash CLI targets
    for new_blocked in (
        Path("data/harvey/new_audit.json"),
        Path("outputs/E1/new_audit.json"),
        Path("outputs/glob_01.json"),
        Path("results/new_audit.json"),
        Path("data/new_audit.json"),
    ):
        rep_dir = verify_analysis(tmp_path, strict=True, write_report=new_blocked)
        assert rep_dir["ok"] is False, f"expected refusal for {new_blocked}"
        assert "Refused overwriting" in rep_dir.get("write_error", "")
        assert not (tmp_path / new_blocked).exists()

    rc_trailing = cli_mod.main(
        ["context", "check-analysis", "--project", str(tmp_path), "--write-report", "new_dir_target/", "--json"]
    )
    assert rc_trailing == 1
    assert not (tmp_path / "new_dir_target").exists()

    # Permitted audit destinations still succeed under --strict + --data + --results filters
    for allowed in (Path(".research/analysis_audit.json"), Path("reports/audit.json")):
        rep_ok = verify_analysis(
            tmp_path,
            data_paths=[tmp_path / "data" / "other.csv"],
            result_paths=[tmp_path / "results" / "other.json"],
            strict=True,
            write_report=allowed,
        )
        assert rep_ok["ok"] is True, f"expected allowed write for {allowed}: {rep_ok}"
        assert (tmp_path / allowed).is_file()


def test_write_report_literal_brackets_quoted_space_commands_globs_and_single_source_isolation(
    tmp_path: Path,
) -> None:
    import research_hub.cli as cli_mod

    def _sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    # Minimal project with NO .paper/claims.yml so single-source protections are verified independently
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "results").mkdir(parents=True)
    (tmp_path / "checkpoints").mkdir(parents=True)
    (tmp_path / "outputs" / "run[1]").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "configs").mkdir(parents=True)
    (tmp_path / ".research" / "runs").mkdir(parents=True)

    (tmp_path / "data" / "splits.csv").write_text(
        "id,split,val\nS1,train,1\nS2,train,2\nS3,test,3\n", encoding="utf-8"
    )
    (tmp_path / "data" / "other.csv").write_text(
        "id,split,val\nO1,train,4\nO2,train,5\nO3,test,6\n", encoding="utf-8"
    )
    (tmp_path / "results" / "main.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.84}}), encoding="utf-8"
    )
    (tmp_path / "results" / "other.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.82}}), encoding="utf-8"
    )
    (tmp_path / "checkpoints" / "model[1].bin").write_bytes(b"BRACKET-BIN-01")
    (tmp_path / "scripts" / "proc step.py").write_text("print('proc step')\n", encoding="utf-8")
    (tmp_path / "scripts" / "run baseline.py").write_text("print('baseline')\n", encoding="utf-8")
    (tmp_path / "scripts" / "nested [1] step.py").write_text("print('nested')\n", encoding="utf-8")
    (tmp_path / "configs" / "my cfg.yml").write_text("mode: eval\n", encoding="utf-8")

    (tmp_path / ".research" / "data_dictionary.yml").write_text(
        "datasets:\n  - path: data/splits.csv\n", encoding="utf-8"
    )
    (tmp_path / ".research" / "project_manifest.yml").write_text(
        "project_name: edge-case-guard\n"
        "research_area: ML\n"
        "research_question: Are bracketed, quoted-space, and glob paths protected?\n"
        "current_stage: experiments\n"
        "entrypoints:\n"
        '  baseline_run: "python \'scripts/run baseline.py\' --eval"\n'
        'last_updated: "2026-12-16"\n',
        encoding="utf-8",
    )
    (tmp_path / ".research" / "experiment_matrix.yml").write_text(
        "experiments:\n"
        "  - id: exp_01\n"
        "    status: completed\n"
        "    seed: 11\n"
        "    output_path: results/main.json\n"
        "  - id: exp_02_globs\n"
        "    status: planned\n"
        "    seed: 12\n"
        '    entrypoint: "bash -lc \\"python \'scripts/nested [1] step.py\'\\""\n'
        "    outputs:\n"
        '      - "./outputs/glob_*.json"\n'
        '      - "planned_*.json"\n'
        '      - "*.json"\n'
        '      - "outputs/run[1]/*.json"\n'
        '      - "outputs/fold[1]/"\n',
        encoding="utf-8",
    )
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps(
            {
                "run_id": "exp_01",
                "execution": {
                    "status": "completed",
                    "command_or_procedure": 'python "scripts/proc step.py" --config="configs/my cfg.yml" --strict',
                },
                "outputs": [
                    {"path": "results/main.json", "sha256": _sha(tmp_path / "results" / "main.json")},
                    {"path": "checkpoints/model[1].bin", "sha256": _sha(tmp_path / "checkpoints" / "model[1].bin")},
                ],
            }
        ),
        encoding="utf-8",
    )

    # Initial strict run succeeds cleanly
    assert (
        cli_mod.main(["context", "check-analysis", "--project", str(tmp_path), "--strict", "--json"])
        == 0
    )

    existing_blocked = [
        Path("data/splits.csv"),
        Path("results/main.json"),
        Path("checkpoints/model[1].bin"),
        Path("scripts/proc step.py"),
        Path("configs/my cfg.yml"),
        Path("scripts/run baseline.py"),
        Path("scripts/nested [1] step.py"),
    ]
    for dest in existing_blocked:
        orig_bytes = (tmp_path / dest).read_bytes()
        rep = verify_analysis(
            tmp_path,
            data_paths=[tmp_path / "data" / "other.csv"],
            result_paths=[tmp_path / "results" / "other.json"],
            strict=True,
            write_report=dest,
        )
        assert rep["ok"] is False, f"expected API refusal for {dest}"
        assert "Refused overwriting" in rep.get("write_error", "")
        assert (tmp_path / dest).read_bytes() == orig_bytes

        rc = cli_mod.main(
            [
                "context",
                "check-analysis",
                "--project",
                str(tmp_path),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                "--write-report",
                str(dest),
                "--json",
            ]
        )
        assert rc == 1, f"expected CLI refusal for {dest}"
        assert (tmp_path / dest).read_bytes() == orig_bytes

    for future_blocked in (
        Path("outputs/glob_01.json"),
        Path("planned_01.json"),
        Path("root_report.json"),
        Path("outputs/run[1]/metric.json"),
        Path("outputs/fold[1]/new.json"),
    ):
        rc_fut = cli_mod.main(
            [
                "context",
                "check-analysis",
                "--project",
                str(tmp_path),
                "--strict",
                "--write-report",
                str(future_blocked),
                "--json",
            ]
        )
        assert rc_fut == 1, f"expected future refusal for {future_blocked}"
        assert not (tmp_path / future_blocked).exists()

    # Follow-up strict check still passes (zero checkpoint corruption) and standard report paths remain writable even with root *.json glob
    for allowed in (Path(".research/analysis_audit.json"), Path("reports/audit.json")):
        rc_ok = cli_mod.main(
            [
                "context",
                "check-analysis",
                "--project",
                str(tmp_path),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                "--write-report",
                str(allowed),
                "--json",
            ]
        )
        assert rc_ok == 0, f"expected allowed write for {allowed}"
        assert (tmp_path / allowed).is_file()


def test_write_report_whole_argument_windows_quoting_and_list2cmdline_equivalence(
    tmp_path: Path,
) -> None:
    import research_hub.cli as cli_mod
    from research_hub.analysis_verifier import cli_check_analysis

    def _sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    # Minimal workspace with NO .paper/claims.yml to isolate command-derived protection
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "results").mkdir(parents=True)
    (tmp_path / "configs").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / ".research" / "runs").mkdir(parents=True)

    (tmp_path / "data" / "splits.csv").write_text(
        "id,split,val\nS1,train,1\nS2,train,2\nS3,test,3\n", encoding="utf-8"
    )
    (tmp_path / "data" / "other.csv").write_text(
        "id,split,val\nO1,train,4\nO2,train,5\nO3,test,6\n", encoding="utf-8"
    )
    (tmp_path / "results" / "main.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.85}}), encoding="utf-8"
    )
    (tmp_path / "results" / "other.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.81}}), encoding="utf-8"
    )

    protected_files = {
        Path("configs/my cfg.yml"): "mode: whole-double\n",
        Path("configs/win list2cmd.yml"): "mode: win-list2cmdline\n",
        Path("configs/single quoted.yml"): "mode: whole-single\n",
        Path("configs/sub whole.yml"): "mode: sub-whole\n",
        Path("configs/list argv cfg.yml"): "mode: list-argv\n",
        Path("scripts/train win.py"): "print('win')\n",
        Path("scripts/sub cmd.py"): "print('sub')\n",
        Path("scripts/run seed=42.py"): "print('seed=42')\n",
        Path("scripts/list driver.py"): "print('list')\n",
    }
    for rel, content in protected_files.items():
        (tmp_path / rel).write_text(content, encoding="utf-8")

    # Root decoy file with trailing word "42.py" must NOT be protected merely because "run seed=42.py" contains '='
    decoy_file = tmp_path / "42.py"
    decoy_file.write_text("# decoy root file\n", encoding="utf-8")

    list2cmd_str = subprocess.list2cmdline(
        ["python", "scripts/train win.py", "--config=configs\\win list2cmd.yml"]
    )
    (tmp_path / ".research" / "data_dictionary.yml").write_text(
        "datasets:\n  - path: data/splits.csv\n", encoding="utf-8"
    )
    (tmp_path / ".research" / "project_manifest.yml").write_text(
        json.dumps(
            {
                "project_name": "win-whole-arg-guard",
                "research_area": "ML",
                "research_question": "Does whole-arg Windows quoting protect referenced paths?",
                "current_stage": "experiments",
                "entrypoints": {
                    "win_list2cmd": list2cmd_str,
                    "single_whole": "python \"scripts/run seed=42.py\" '--config=configs/single quoted.yml'",
                    "nested_bash": 'bash -lc "python \'scripts/sub cmd.py\' \\"--config=configs/sub whole.yml\\""',
                },
                "last_updated": "2026-12-16",
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".research" / "experiment_matrix.yml").write_text(
        json.dumps(
            {
                "experiments": [
                    {
                        "id": "exp_whole",
                        "status": "completed",
                        "seed": 42,
                        "command": ["python", "scripts/list driver.py", "--config=configs/list argv cfg.yml"],
                        "output_path": "results/main.json",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".research" / "runs" / "exp_whole.json").write_text(
        json.dumps(
            {
                "run_id": "exp_whole",
                "execution": {
                    "status": "completed",
                    "command_or_procedure": 'python "--config=configs/my cfg.yml" --strict',
                },
                "outputs": [
                    {"path": "results/main.json", "sha256": _sha(tmp_path / "results" / "main.json")},
                ],
            }
        ),
        encoding="utf-8",
    )

    assert (
        cli_mod.main(["context", "check-analysis", "--project", str(tmp_path), "--strict", "--json"])
        == 0
    )

    cli_mod_sample = {
        Path("configs/my cfg.yml"),
        Path("configs/run -v2.yml"),
        Path("configs/train.yml"),
        Path("configs/srun_sub.yml"),
        Path("configs/ap_mid.yml"),
        Path("scripts/bash.py"),
        Path("scripts/'alpha.py"),
        Path("outputs/win_trail/metrics.json"),
    }
    for rel in protected_files:
        orig_bytes = (tmp_path / rel).read_bytes()

        rep = verify_analysis(
            tmp_path,
            data_paths=[tmp_path / "data" / "other.csv"],
            result_paths=[tmp_path / "results" / "other.json"],
            strict=True,
            write_report=rel,
        )
        assert rep["ok"] is False, f"verify_analysis did not block {rel}"
        assert "Refused overwriting" in rep.get("write_error", "")
        assert (tmp_path / rel).read_bytes() == orig_bytes

        if rel in cli_mod_sample:
            rc_cli = cli_mod.main(
                [
                    "context",
                    "check-analysis",
                    "--project",
                    str(tmp_path),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    f"--write-report={rel}",
                    "--json",
                ]
            )
            assert rc_cli == 1, f"cli_mod did not block {rel}"
            assert (tmp_path / rel).read_bytes() == orig_bytes

        rc_sub = cli_check_analysis(
            [
                "--project",
                str(tmp_path),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_sub == 1, f"cli_check_analysis did not block {rel}"
        assert (tmp_path / rel).read_bytes() == orig_bytes

    # Allowed destination and non-protected decoy still succeed without false positives
    for allowed_rel in (Path(".research/whole_arg_audit.json"), Path("42.py")):
        assert (
            cli_check_analysis(
                [
                    "--project",
                    str(tmp_path),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    "--write-report",
                    str(allowed_rel),
                    "--json",
                ]
            )
            == 0
        )
        assert (tmp_path / allowed_rel).is_file()


def test_write_report_structured_argv_hyphens_semicolons_and_windows_metachar_filenames(
    tmp_path: Path,
) -> None:
    import research_hub.cli as cli_mod
    from research_hub.analysis_verifier import cli_check_analysis

    def _sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    # Minimal workspace with NO .paper/claims.yml to isolate command-derived protection
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "results").mkdir(parents=True)
    (tmp_path / "configs").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / ".research" / "runs").mkdir(parents=True)

    (tmp_path / "data" / "splits.csv").write_text(
        "id,split,val\nS1,train,1\nS2,train,2\nS3,test,3\n", encoding="utf-8"
    )
    (tmp_path / "data" / "other.csv").write_text(
        "id,split,val\nO1,train,4\nO2,train,5\nO3,test,6\n", encoding="utf-8"
    )
    (tmp_path / "results" / "main.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.87}}), encoding="utf-8"
    )
    (tmp_path / "results" / "other.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.81}}), encoding="utf-8"
    )

    protected_files = {
        Path("configs/run -v2.yml"): "mode: struct-hyphen\n",
        Path("configs/run;final.yml"): "mode: struct-semicolon\n",
        Path("configs/short -v2;final.yml"): "mode: short-attached\n",
        Path("configs/win -v2;final.yml"): "mode: win-slash\n",
        Path("configs/d'arcy;v2.yml"): "mode: apostrophe-semicolon\n",
        Path("configs/train.yml"): "mode: mixed-list\n",
        Path("configs/post_dd.yml"): "mode: post-dd\n",
        Path("configs/run -v2.escaped.yml"): "mode: posix-hyphen\n",
        Path("scripts/list driver.py"): "print('list-driver')\n",
        Path("scripts/fit&eval.py"): "print('fit&eval')\n",
        Path("scripts/o'neill_fit.py"): "print('oneill')\n",
        Path("scripts/prep.sh"): "#!/bin/sh\n",
        Path("scripts/train.py"): "print('train')\n",
        Path("scripts/my cool script.py"): "print('cool')\n",
        Path("scripts/my decoyfree step.py"): "print('span3')\n",
        Path("EXP_1=baseline.py"): "print('exp1')\n",
        Path("-weird.yml"): "mode: leading-dash\n",
        Path("-pos-dd.yml"): "mode: pos-after-dd\n",
    }
    for rel, content in protected_files.items():
        (tmp_path / rel).write_text(content, encoding="utf-8")

    # Root decoys must NOT be blocked when referenced paths stay intact
    decoys = [
        Path("2.yml"),
        Path("v2.yml"),
        Path("final.yml"),
        Path("eval.py"),
        Path("baseline.py"),
        Path("script.py"),
        Path("weird.yml"),
        Path("decoyfree.py"),
    ]
    for d in decoys:
        (tmp_path / d).write_text(f"# decoy {d.name}\n", encoding="utf-8")

    win_fit_eval = subprocess.list2cmdline(["python", "scripts/fit&eval.py", "--strict"])
    win_apostrophe_dir = subprocess.list2cmdline(
        ["python", "scripts/o'neill_fit.py", "--config=configs/d'arcy;v2.yml", "--out-dir", "outputs\\win_trail\\", "--strict"]
    )

    (tmp_path / ".research" / "data_dictionary.yml").write_text(
        "datasets:\n  - path: data/splits.csv\n", encoding="utf-8"
    )
    (tmp_path / ".research" / "project_manifest.yml").write_text(
        json.dumps(
            {
                "project_name": "structured-argv-and-win-metachars",
                "research_area": "ML",
                "research_question": "Are structured list[str] flags and Windows unquoted metachars protected?",
                "current_stage": "experiments",
                "entrypoints": {
                    "win_fit_eval": win_fit_eval,
                    "win_apostrophe": win_apostrophe_dir,
                    "exp_assign_file": "python EXP_1=baseline.py --config=-weird.yml",
                    "mixed_cmd_list": ["scripts/prep.sh", "scripts/train.py --config=configs/train.yml"],
                    "posix_multispace": r"python scripts/my\ cool\ script.py configs/run\ -v2.escaped.yml -- -pos-dd.yml",
                    "posix_three_word_sq": "python 'scripts/my decoyfree step.py'",
                },
                "last_updated": "2026-12-16",
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".research" / "experiment_matrix.yml").write_text(
        json.dumps(
            {
                "experiments": [
                    {
                        "id": "exp_struct_hyphen",
                        "status": "completed",
                        "seed": 11,
                        "command": ["python", "scripts/list driver.py", "--config=configs/run -v2.yml"],
                        "output_path": "results/main.json",
                    },
                    {
                        "id": "exp_struct_semicolon",
                        "status": "completed",
                        "seed": 12,
                        "argv": [
                            "python",
                            "scripts/list driver.py",
                            "--config=configs/run;final.yml",
                            "-cconfigs/short -v2;final.yml",
                            "/config:configs/win -v2;final.yml",
                            "--out-dir=outputs/struct_dir -v2;1/",
                        ],
                        "output_path": "results/main.json",
                    },
                    {
                        "id": "exp_venv_dd",
                        "status": "completed",
                        "seed": 13,
                        "command": ["./.venv/bin/python", "--", "--config=configs/post_dd.yml"],
                        "output_path": "results/main.json",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps(
            {
                "run_id": "exp_01",
                "execution": {
                    "status": "completed",
                    "command_or_procedure": win_fit_eval,
                },
                "outputs": [
                    {"path": "results/main.json", "sha256": _sha(tmp_path / "results" / "main.json")},
                ],
            }
        ),
        encoding="utf-8",
    )

    assert (
        cli_mod.main(["context", "check-analysis", "--project", str(tmp_path), "--strict", "--json"])
        == 0
    )

    cli_mod_sample = {
        Path("configs/my cfg.yml"),
        Path("configs/run -v2.yml"),
        Path("configs/train.yml"),
        Path("configs/srun_sub.yml"),
        Path("configs/ap_mid.yml"),
        Path("scripts/bash.py"),
        Path("scripts/'alpha.py"),
        Path("outputs/win_trail/metrics.json"),
    }
    for rel in protected_files:
        orig_bytes = (tmp_path / rel).read_bytes()

        rep = verify_analysis(
            tmp_path,
            data_paths=[tmp_path / "data" / "other.csv"],
            result_paths=[tmp_path / "results" / "other.json"],
            strict=True,
            write_report=rel,
        )
        assert rep["ok"] is False, f"verify_analysis did not block {rel}"
        assert "Refused overwriting" in rep.get("write_error", "")
        assert (tmp_path / rel).read_bytes() == orig_bytes

        if rel in cli_mod_sample:
            rc_cli = cli_mod.main(
                [
                    "context",
                    "check-analysis",
                    "--project",
                    str(tmp_path),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    f"--write-report={rel}",
                    "--json",
                ]
            )
            assert rc_cli == 1, f"cli_mod did not block {rel}"
            assert (tmp_path / rel).read_bytes() == orig_bytes

        rc_sub = cli_check_analysis(
            [
                "--project",
                str(tmp_path),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_sub == 1, f"cli_check_analysis did not block {rel}"
        assert (tmp_path / rel).read_bytes() == orig_bytes

    for future_dir_child in (
        Path("outputs/struct_dir -v2;1/new.json"),
        Path("outputs/win_trail/new.json"),
    ):
        rep_fut = verify_analysis(
            tmp_path,
            data_paths=[tmp_path / "data" / "other.csv"],
            result_paths=[tmp_path / "results" / "other.json"],
            strict=True,
            write_report=future_dir_child,
        )
        assert rep_fut["ok"] is False, f"expected future dir refusal for {future_dir_child}"
        assert not (tmp_path / future_dir_child).exists()

        assert (
            cli_check_analysis(
                [
                    "--project",
                    str(tmp_path),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    "--write-report",
                    str(future_dir_child),
                    "--json",
                ]
            )
            == 1
        )
        assert not (tmp_path / future_dir_child).exists()

    for allowed_rel in (*decoys, Path(".research/analysis_audit.json"), Path("reports/audit.json")):
        assert (
            cli_check_analysis(
                [
                    "--project",
                    str(tmp_path),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    "--write-report",
                    str(allowed_rel),
                    "--json",
                ]
            )
            == 0
        )
        assert (tmp_path / allowed_rel).is_file()


def test_write_report_script_c_option_and_mixed_separator_windows_trailing_backslash(
    tmp_path: Path,
) -> None:
    import research_hub.cli as cli_mod
    from research_hub.analysis_verifier import cli_check_analysis

    def _sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    # Minimal workspace with NO .paper/claims.yml to isolate command-derived protection
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "results").mkdir(parents=True)
    (tmp_path / "configs").mkdir(parents=True)
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "outputs" / "win_trail").mkdir(parents=True)
    (tmp_path / ".research" / "runs").mkdir(parents=True)

    (tmp_path / "data" / "splits.csv").write_text(
        "id,split,val\nS1,train,1\nS2,train,2\nS3,test,3\n", encoding="utf-8"
    )
    (tmp_path / "data" / "other.csv").write_text(
        "id,split,val\nO1,train,4\nO2,train,5\nO3,test,6\n", encoding="utf-8"
    )
    (tmp_path / "results" / "main.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.88}}), encoding="utf-8"
    )
    (tmp_path / "results" / "other.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.81}}), encoding="utf-8"
    )

    protected_files = {
        Path("configs/my cfg.yml"): "mode: script-c-quoted\n",
        Path("configs/run -v2.yml"): "mode: script-c-struct\n",
        Path("configs/bash_script cfg.yml"): "mode: bash-script-c\n",
        Path("configs/mod cfg.yml"): "mode: py-module-c\n",
        Path("configs/sub cfg.yml"): "mode: nested-bash-lc\n",
        Path("configs/train.yml"): "mode: mixed-trail\n",
        Path("configs/ap_mid.yml"): "mode: win-apostrophe-mid\n",
        Path("scripts/train.py"): "print('train')\n",
        Path("scripts/run.sh"): "#!/bin/sh\n",
        Path("scripts/sub.py"): "print('sub')\n",
        Path("scripts/uv_sub.py"): "print('uv-sub')\n",
        Path("scripts/srun_sub.sh"): "#!/bin/sh\n",
        Path("scripts/bash.py"): "print('bash-script')\n",
        Path("scripts/'alpha.py"): "print('alpha')\n",
        Path("scripts/beta'.py"): "print('beta')\n",
        Path("'alpha.py"): "print('root-alpha')\n",
        Path("beta'.py"): "print('root-beta')\n",
        Path("configs/future_trail_cfg.yml"): "mode: future-trail-next\n",
        Path("configs/srun_sub.yml"): "mode: srun-sub\n",
        Path("outputs/win_trail/metrics.json"): json.dumps({"n": 3, "metrics": {"acc": 0.9}}),
    }
    for rel, content in protected_files.items():
        (tmp_path / rel).write_text(content, encoding="utf-8")

    # Root decoys that must NEVER be blocked by -c config splits
    decoys = [
        Path("cfg.yml"),
        Path("2.yml"),
        Path("v2.yml"),
    ]
    for d in decoys:
        (tmp_path / d).write_text(f"# decoy {d.name}\n", encoding="utf-8")

    # Build mixed-separator Windows trailing-backslash command deterministically across platforms
    mixed_trail = "outputs/win_trail\\"
    mixed_future_trail = "outputs/future_trail\\"
    cmd_mixed = subprocess.list2cmdline(["python", "scripts/train.py", "--out-dir", mixed_trail, "--config=configs/train.yml"])
    cmd_future_trail = subprocess.list2cmdline(
        ["python", "scripts/train.py", "--out-dir", mixed_future_trail, "--config=configs/future_trail_cfg.yml"]
    )
    cmd_win_apostrophes = subprocess.list2cmdline(
        ["python", "scripts/'alpha.py", "--config=configs/ap_mid.yml", "scripts/beta'.py"]
    )
    cmd_root_apostrophes = subprocess.list2cmdline(
        ["python", "'alpha.py", "--config=configs/ap_mid.yml", "beta'.py"]
    )

    (tmp_path / ".research" / "data_dictionary.yml").write_text(
        "datasets:\n  - path: data/splits.csv\n", encoding="utf-8"
    )
    (tmp_path / ".research" / "project_manifest.yml").write_text(
        json.dumps(
            {
                "project_name": "p103-p104-guard",
                "research_area": "ML",
                "research_question": "Are script -c configs and mixed Windows trailing backslashes protected?",
                "current_stage": "experiments",
                "entrypoints": {
                    "script_c_quoted": 'python scripts/train.py -c "configs/my cfg.yml"',
                    "bash_py_script_c": 'uv run ./scripts/bash.py -c "configs/planned_bash_py -v2.yml" --command "configs/planned_cmd -v2.yml"',
                    "bash_script_c": 'bash scripts/run.sh -c "configs/bash_script cfg.yml"',
                    "py_module_c": 'python -m pkg.train -c "configs/mod cfg.yml"',
                    "srun_ce_wrap": 'srun -u bash -ce "scripts/srun_sub.sh --config=configs/srun_sub.yml"',
                    "legit_bash_lc": 'bash -lc "python \'scripts/sub.py\' -c \'configs/sub cfg.yml\'"',
                    "legit_uv_wrap": 'uv run --with pyyaml bash -lc "python \'scripts/uv_sub.py\'"',
                    "sq_three_word_uncreated": "python scripts/train.py -c 'configs/planned -v2.yml cfg.yml'",
                    "mixed_win_trail": cmd_mixed,
                    "future_win_trail": cmd_future_trail,
                    "win_apostrophe_span": cmd_win_apostrophes,
                    "root_apostrophe_span": cmd_root_apostrophes,
                },
                "last_updated": "2026-12-17",
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".research" / "experiment_matrix.yml").write_text(
        json.dumps(
            {
                "experiments": [
                    {
                        "id": "exp_struct_c_existing",
                        "status": "completed",
                        "seed": 11,
                        "command": ["python", "scripts/train.py", "-c", "configs/run -v2.yml"],
                        "output_path": "results/main.json",
                    },
                    {
                        "id": "exp_struct_c_planned",
                        "status": "planned",
                        "seed": 12,
                        "command": ["python", "scripts/train.py", "-c", "configs/planned -v2.yml"],
                        "output_path": "results/planned_c.json",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps(
            {
                "run_id": "exp_01",
                "execution": {
                    "status": "completed",
                    "command_or_procedure": cmd_mixed,
                },
                "outputs": [
                    {"path": "results/main.json", "sha256": _sha(tmp_path / "results" / "main.json")},
                ],
            }
        ),
        encoding="utf-8",
    )

    assert (
        cli_mod.main(["context", "check-analysis", "--project", str(tmp_path), "--strict", "--json"])
        == 0
    )

    cli_mod_sample = {
        Path("configs/my cfg.yml"),
        Path("configs/run -v2.yml"),
        Path("configs/train.yml"),
        Path("configs/srun_sub.yml"),
        Path("configs/ap_mid.yml"),
        Path("scripts/bash.py"),
        Path("scripts/'alpha.py"),
        Path("outputs/win_trail/metrics.json"),
    }
    for rel in protected_files:
        orig_bytes = (tmp_path / rel).read_bytes()

        rep = verify_analysis(
            tmp_path,
            data_paths=[tmp_path / "data" / "other.csv"],
            result_paths=[tmp_path / "results" / "other.json"],
            strict=True,
            write_report=rel,
        )
        assert rep["ok"] is False, f"verify_analysis did not block {rel}"
        assert "Refused overwriting" in rep.get("write_error", "")
        assert (tmp_path / rel).read_bytes() == orig_bytes

        if rel in cli_mod_sample:
            rc_cli = cli_mod.main(
                [
                    "context",
                    "check-analysis",
                    "--project",
                    str(tmp_path),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    f"--write-report={rel}",
                    "--json",
                ]
            )
            assert rc_cli == 1, f"cli_mod did not block {rel}"
            assert (tmp_path / rel).read_bytes() == orig_bytes

        rc_sub = cli_check_analysis(
            [
                "--project",
                str(tmp_path),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_sub == 1, f"cli_check_analysis did not block {rel}"
        assert (tmp_path / rel).read_bytes() == orig_bytes

    for future_blocked in (
        Path("configs/planned -v2.yml"),
        Path("configs/planned_bash_py -v2.yml"),
        Path("configs/planned_cmd -v2.yml"),
        Path("configs/planned -v2.yml cfg.yml"),
        Path("outputs/win_trail/new.json"),
        Path("outputs/future_trail/new.json"),
    ):
        rep_fut = verify_analysis(
            tmp_path,
            data_paths=[tmp_path / "data" / "other.csv"],
            result_paths=[tmp_path / "results" / "other.json"],
            strict=True,
            write_report=future_blocked,
        )
        assert rep_fut["ok"] is False, f"expected future refusal for {future_blocked}"
        assert not (tmp_path / future_blocked).exists()

        assert (
            cli_check_analysis(
                [
                    "--project",
                    str(tmp_path),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    f"--write-report={future_blocked}",
                    "--json",
                ]
            )
            == 1
        )
        assert not (tmp_path / future_blocked).exists()

    for allowed_rel in (*decoys, Path(".research/analysis_audit.json"), Path("reports/audit.json")):
        assert (
            cli_check_analysis(
                [
                    "--project",
                    str(tmp_path),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    f"--write-report={allowed_rel}",
                    "--json",
                ]
            )
            == 0
        )
        assert (tmp_path / allowed_rel).is_file()


def test_write_report_python_inline_c_attached_subcmd_and_future_posix_escapes(
    tmp_path: Path,
) -> None:
    import research_hub.cli as cli_mod
    from research_hub.analysis_verifier import cli_check_analysis

    def _sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    def _setup_base(ws: Path) -> None:
        (ws / "data").mkdir(parents=True)
        (ws / "results").mkdir(parents=True)
        (ws / "configs").mkdir(parents=True)
        (ws / "scripts").mkdir(parents=True)
        (ws / "outputs").mkdir(parents=True)
        (ws / ".research" / "runs").mkdir(parents=True)
        (ws / "data" / "splits.csv").write_text(
            "id,split,val\nS1,train,1\nS2,train,2\nS3,test,3\n", encoding="utf-8"
        )
        (ws / "data" / "other.csv").write_text(
            "id,split,val\nO1,train,4\nO2,train,5\nO3,test,6\n", encoding="utf-8"
        )
        (ws / "results" / "main.json").write_text(
            json.dumps({"n": 3, "metrics": {"auc": 0.88}}), encoding="utf-8"
        )
        (ws / "results" / "other.json").write_text(
            json.dumps({"n": 3, "metrics": {"auc": 0.81}}), encoding="utf-8"
        )
        (ws / ".research" / "data_dictionary.yml").write_text(
            "datasets:\n  - path: data/splits.csv\n", encoding="utf-8"
        )

    def _assert_blocked_all_entrypoints(ws: Path, rel: Path, *, existing: bool, orig_bytes: bytes | None = None) -> None:
        target = ws / rel
        rep = verify_analysis(
            ws,
            data_paths=[ws / "data" / "other.csv"],
            result_paths=[ws / "results" / "other.json"],
            strict=True,
            write_report=rel,
        )
        assert rep["ok"] is False, f"verify_analysis did not block {rel}"
        assert "Refused overwriting" in rep.get("write_error", "")
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

        rc_cli = cli_mod.main(
            [
                "context",
                "check-analysis",
                "--project",
                str(ws),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_cli == 1, f"cli_mod did not block {rel}"
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

        rc_sub = cli_check_analysis(
            [
                "--project",
                str(ws),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_sub == 1, f"cli_check_analysis did not block {rel}"
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

    # Part A: All combinations of python -c "open('outputs/inline_out.csv', 'w')"
    # (existing byte-preservation & future non-creation) x (3 metadata sources) x (string & list argv) x (all entrypoints)
    cmd_str = 'python -c "open(\'outputs/inline_out.csv\', \'w\')"'
    cmd_list = ["python", "-c", "open('outputs/inline_out.csv', 'w')"]
    inline_rel = Path("outputs/inline_out.csv")

    for existing in (True, False):
        for source_kind in ("manifest", "experiment_matrix", "run_receipt"):
            for argv_form, cmd_val in (("str", cmd_str), ("list", cmd_list)):
                ws = tmp_path / f"combo_{'ex' if existing else 'fut'}_{source_kind}_{argv_form}"
                _setup_base(ws)
                orig_bytes: bytes | None = None
                if existing:
                    orig_bytes = b"col,val\nsentinel,42\n"
                    (ws / inline_rel).write_bytes(orig_bytes)

                if source_kind == "manifest":
                    (ws / ".research" / "project_manifest.yml").write_text(
                        json.dumps(
                            {
                                "project_name": "p103-combo",
                                "research_area": "ML",
                                "research_question": "Inline python -c protected?",
                                "current_stage": "experiments",
                                "entrypoints": {"inline_job": cmd_val},
                                "last_updated": "2026-12-17",
                            }
                        ),
                        encoding="utf-8",
                    )
                elif source_kind == "experiment_matrix":
                    (ws / ".research" / "experiment_matrix.yml").write_text(
                        json.dumps(
                            {
                                "experiments": [
                                    {
                                        "id": "exp_inline",
                                        "status": "completed" if existing else "planned",
                                        "seed": 7,
                                        "command": cmd_val,
                                        "output_path": "results/main.json" if existing else "results/planned.json",
                                    }
                                ]
                            }
                        ),
                        encoding="utf-8",
                    )
                else:
                    (ws / ".research" / "runs" / "exp_01.json").write_text(
                        json.dumps(
                            {
                                "run_id": "exp_01",
                                "execution": {
                                    "status": "completed" if existing else "planned",
                                    "command_or_procedure": cmd_val,
                                },
                                "outputs": [
                                    {"path": "results/main.json", "sha256": _sha(ws / "results" / "main.json")},
                                ],
                            }
                        ),
                        encoding="utf-8",
                    )

                _assert_blocked_all_entrypoints(ws, inline_rel, existing=existing, orig_bytes=orig_bytes)

    # Part B: Inline AST/Rscript variants, P2-A (--command=/--cmd=), P2-B (uncreated POSIX \-escapes)
    ws_v = tmp_path / "variants"
    _setup_base(ws_v)
    (ws_v / "outputs" / "win_trail").mkdir(parents=True)
    (ws_v / "scripts" / "train.py").write_text("print('train')\n", encoding="utf-8")
    (ws_v / "configs" / "train.yml").write_text("mode: win-trail\n", encoding="utf-8")
    (ws_v / "outputs" / "win_trail" / "metrics.json").write_text(
        json.dumps({"n": 3, "metrics": {"acc": 0.91}}), encoding="utf-8"
    )

    # Existing files & decoys that must remain WRITABLE
    writable_decoys = [
        Path("cfg.yml"),
        Path("configs/my"),
        Path("configs/cmd"),
        Path("configs/struct"),
        Path("script.py"),
        Path("2.yml"),
        Path("v2.yml"),
        Path("w"),
        Path("c"),
    ]
    for d in writable_decoys:
        (ws_v / d).write_text(f"# decoy {d}\n", encoding="utf-8")

    # Pre-existing inline target for byte preservation check
    existing_path_inline = Path("outputs/path_inline.csv")
    existing_path_bytes = b"k,v\n1,99\n"
    (ws_v / existing_path_inline).write_bytes(existing_path_bytes)

    # Mixed-separator Windows trailing-backslash dir + config
    cmd_mixed = subprocess.list2cmdline(
        ["python", "scripts/train.py", "--out-dir", "outputs/win_trail\\", "--config=configs/train.yml"]
    )

    (ws_v / ".research" / "project_manifest.yml").write_text(
        json.dumps(
            {
                "project_name": "p103-p2ab-variants",
                "research_area": "ML",
                "research_question": "Inline AST/Rscript, attached --command/--cmd, and future POSIX escapes?",
                "current_stage": "experiments",
                "entrypoints": {
                    "py_path_write_text": "python -c \"from pathlib import Path; Path('outputs/path_inline.csv').write_text('ok')\"",
                    "py_path_div": "python -c \"from pathlib import Path; (Path('outputs') / 'path_div.csv').write_text('ok')\"",
                    "py_os_path_join": "python -c \"import os; open(os.path.join('outputs', 'join_inline.csv'), 'w')\"",
                    "py_var_plus": "python -c \"base = 'outputs/'; p = base + 'var_inline.csv'; open(p, 'w')\"",
                    "py_fstring_glob": "python -c \"open(f'outputs/fold_{fold_id}.csv', 'w')\"",
                    "py_fstring_scalar": "python -c \"k = 3; open(f'outputs/scalar_{k}.csv', 'w')\"",
                    "py_subprocess_sub": "python -c \"import subprocess; subprocess.run(['python', 'scripts/sub_inline.py', '--out=outputs/sub_inline.csv'])\"",
                    "py_makedirs": "python -c \"import os; os.makedirs('outputs/inline_dir', exist_ok=True)\"",
                    "py_path_mkdir": "python -c \"from pathlib import Path; Path('outputs/mk_dir').mkdir(parents=True, exist_ok=True)\"",
                    "py_path_div_mkdir": "python -c \"from pathlib import Path; (Path('outputs') / 'mk_dir2').mkdir()\"",
                    "py_path_div_open": "python -c \"from pathlib import Path; (Path('outputs') / 'noext').open('w')\"",
                    "py_sq_spaced": 'python -c \'open("outputs/spaced inline.csv", "w")\'',
                    "py_attached_c": 'python -c"open(\'outputs/attached_c.csv\', \'w\')"',
                    "py_uc_flag": 'python -uc "open(\'outputs/uc_inline.csv\', \'w\')"',
                    "py_syntax_err_fallback": "python -c \"open('outputs/syntax_err.csv', 'w'\"",
                    "py_comma_join_no_crash": "python -c \"s = ','.join(['a', 'b'])\"",
                    "rscript_e": 'Rscript -e "write.csv(df, \'outputs/r_inline.csv\')"',
                    "rscript_expr": 'Rscript --expr="write.csv(df, \'outputs/r_expr.csv\')"',
                    "rscript_e_attached": 'Rscript -e"write.csv(df, \'outputs/r_attached.csv\')"',
                    "p2a_command_eq": 'python scripts/train.py --command="configs/my cfg.yml"',
                    "p2a_cmd_eq": 'python scripts/train.py --cmd="configs/cmd cfg.yml"',
                    "p2a_struct_cmd": ["python", "scripts/train.py", "--command=configs/struct cmd.yml"],
                    "p2b_future_script": r"python my\ cool\ script.py",
                    "p2b_future_dash_v2": r"python scripts/train.py --config=run\ -v2.yml",
                    "win_trail_and_cfg": cmd_mixed,
                    "md_flag_stays_writable": "python scripts/train.py --notes=docs/uncreated_notes.md",
                },
                "last_updated": "2026-12-17",
            }
        ),
        encoding="utf-8",
    )

    # Verify existing protected targets preserve bytes
    for rel, orig in (
        (existing_path_inline, existing_path_bytes),
        (Path("configs/train.yml"), (ws_v / "configs" / "train.yml").read_bytes()),
        (Path("outputs/win_trail/metrics.json"), (ws_v / "outputs" / "win_trail" / "metrics.json").read_bytes()),
    ):
        rep = verify_analysis(
            ws_v,
            data_paths=[ws_v / "data" / "other.csv"],
            result_paths=[ws_v / "results" / "other.json"],
            strict=True,
            write_report=rel,
        )
        assert rep["ok"] is False, f"expected refusal for existing {rel}"
        assert (ws_v / rel).read_bytes() == orig

    # Verify future protected targets are refused without creating files
    for future_rel in (
        Path("outputs/path_div.csv"),
        Path("outputs/join_inline.csv"),
        Path("outputs/var_inline.csv"),
        Path("outputs/fold_9.csv"),
        Path("outputs/scalar_3.csv"),
        Path("scripts/sub_inline.py"),
        Path("outputs/sub_inline.csv"),
        Path("outputs/inline_dir/new.json"),
        Path("outputs/mk_dir/new.json"),
        Path("outputs/mk_dir2/new.json"),
        Path("outputs/noext"),
        Path("outputs/spaced inline.csv"),
        Path("outputs/attached_c.csv"),
        Path("outputs/uc_inline.csv"),
        Path("outputs/syntax_err.csv"),
        Path("outputs/r_inline.csv"),
        Path("outputs/r_expr.csv"),
        Path("outputs/r_attached.csv"),
        Path("configs/my cfg.yml"),
        Path("configs/cmd cfg.yml"),
        Path("configs/struct cmd.yml"),
        Path("my cool script.py"),
        Path("run -v2.yml"),
        Path("outputs/win_trail/new.json"),
    ):
        rep_fut = verify_analysis(
            ws_v,
            data_paths=[ws_v / "data" / "other.csv"],
            result_paths=[ws_v / "results" / "other.json"],
            strict=True,
            write_report=future_rel,
        )
        assert rep_fut["ok"] is False, f"expected future refusal for {future_rel}"
        assert "Refused overwriting" in rep_fut.get("write_error", "")
        assert not (ws_v / future_rel).exists()

    for future_cli_rel in (
        Path("outputs/mk_dir/new.json"),
        Path("outputs/mk_dir2/new.json"),
        Path("outputs/noext"),
    ):
        assert (
            cli_check_analysis(
                [
                    "--project",
                    str(ws_v),
                    "--data",
                    "data/other.csv",
                    "--results",
                    "results/other.json",
                    "--strict",
                    f"--write-report={future_cli_rel}",
                    "--json",
                ]
            )
            == 1
        )
        assert not (ws_v / future_cli_rel).exists()

    # Verify all decoys + .md flag target + report paths remain writable
    for allowed_rel in (
        *writable_decoys,
        Path("outputs/syntax_err.csv,"),
        Path("docs/uncreated_notes.md"),
        Path(".research/analysis_audit.json"),
    ):
        rc = cli_check_analysis(
            [
                "--project",
                str(ws_v),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={allowed_rel}",
                "--json",
            ]
        )
        assert rc == 0, f"expected writable path {allowed_rel} to succeed"
        assert (ws_v / allowed_rel).is_file()


def test_write_report_v1128_astra_boundary_closures(tmp_path: Path) -> None:
    """Verify v1.12.8 boundary fixes P1-05..P1-09 plus negative/decoy writable paths."""
    import research_hub.cli as cli_mod
    from research_hub.analysis_verifier import cli_check_analysis

    def _sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    def _setup_ws(ws: Path) -> None:
        (ws / "data").mkdir(parents=True)
        (ws / "results").mkdir(parents=True)
        (ws / "configs").mkdir(parents=True)
        (ws / "scripts").mkdir(parents=True)
        (ws / "outputs").mkdir(parents=True)
        (ws / ".research" / "runs").mkdir(parents=True)
        (ws / "data" / "splits.csv").write_text(
            "id,split,val\nS1,train,1\nS2,train,2\nS3,test,3\n", encoding="utf-8"
        )
        (ws / "data" / "other.csv").write_text(
            "id,split,val\nO1,train,4\nO2,train,5\nO3,test,6\n", encoding="utf-8"
        )
        (ws / "results" / "main.json").write_text(
            json.dumps({"n": 3, "metrics": {"auc": 0.88}}), encoding="utf-8"
        )
        (ws / "results" / "other.json").write_text(
            json.dumps({"n": 3, "metrics": {"auc": 0.81}}), encoding="utf-8"
        )
        (ws / ".research" / "data_dictionary.yml").write_text(
            "datasets:\n  - path: data/splits.csv\n", encoding="utf-8"
        )

    def _assert_blocked_all(ws: Path, rel: Path, *, existing: bool, orig_bytes: bytes | None = None) -> None:
        target = ws / rel
        rep = verify_analysis(
            ws,
            data_paths=[ws / "data" / "other.csv"],
            result_paths=[ws / "results" / "other.json"],
            strict=True,
            write_report=rel,
        )
        assert rep["ok"] is False, f"verify_analysis did not block {rel}"
        assert "Refused overwriting" in rep.get("write_error", "")
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

        rc_cli = cli_mod.main(
            [
                "context",
                "check-analysis",
                "--project",
                str(ws),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_cli == 1, f"cli_mod did not block {rel}"
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

        rc_sub = cli_check_analysis(
            [
                "--project",
                str(ws),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_sub == 1, f"cli_check_analysis did not block {rel}"
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

    # Part A: Representative P1-05..P1-09 matrix across metadata sources x existing/future x string/list
    repro_matrix: list[tuple[str, str | list[str], Path, Path | None]] = [
        (
            "p105_rscript_str",
            'Rscript -e "df <- data.frame(x=1)" -e "write.csv(df, \'outputs/r_out.csv\')"',
            Path("outputs/r_out.csv"),
            None,
        ),
        (
            "p105_rscript_list",
            ["Rscript", "-e", "df <- data.frame(x=1)", "-e", "write.csv(df, 'outputs/r_out_list.csv')"],
            Path("outputs/r_out_list.csv"),
            None,
        ),
        (
            "p106_fstring_fmt_str",
            "python -c \"k = '3'; open(f'outputs/fold_{k:0>2}.csv', 'w')\"",
            Path("outputs/fold_03.csv"),
            Path("outputs/fold_3.csv"),
        ),
        (
            "p106_fstring_fmt_list",
            ["python", "-c", "k = '3'; open(f'outputs/fold_{k:0>2}.csv', 'w')"],
            Path("outputs/fold_03.csv"),
            Path("outputs/fold_3.csv"),
        ),
        (
            "p107_uc_sq",
            'python -uc\'open("outputs/att.csv", "w")\'',
            Path("outputs/att.csv"),
            Path("w"),
        ),
        (
            "p108_uv_dd_str",
            "uv run -- python -c \"open('outputs/uv_sub.csv', 'w')\"",
            Path("outputs/uv_sub.csv"),
            None,
        ),
        (
            "p108_uv_dd_list",
            ["uv", "run", "--", "python", "-c", "open('outputs/uv_sub_list.csv', 'w')"],
            Path("outputs/uv_sub_list.csv"),
            None,
        ),
        (
            "p108_env_dd_str",
            "env -- python -c \"open('outputs/env.csv', 'w')\"",
            Path("outputs/env.csv"),
            None,
        ),
        (
            "p109_cmd_tail_str",
            "cmd /c python -c \"open('outputs/cmd_sub.csv', 'w')\"",
            Path("outputs/cmd_sub.csv"),
            None,
        ),
        (
            "p109_cmd_tail_list",
            ["cmd", "/c", "python", "-c", "open('outputs/cmd_sub_list.csv', 'w')"],
            Path("outputs/cmd_sub_list.csv"),
            None,
        ),
    ]

    for case_name, cmd_val, target_rel, decoy_rel in repro_matrix:
        for existing in (True, False):
            for source_kind in ("manifest", "experiment_matrix", "run_receipt"):
                ws = tmp_path / f"{case_name}_{'ex' if existing else 'fut'}_{source_kind}"
                _setup_v1129_ws(ws)
                orig_bytes: bytes | None = None
                if existing:
                    orig_bytes = b"col,val\nsentinel,1128\n"
                    (ws / target_rel).write_bytes(orig_bytes)
                if decoy_rel is not None:
                    (ws / decoy_rel).write_text("# decoy\n", encoding="utf-8")

                if source_kind == "manifest":
                    (ws / ".research" / "project_manifest.yml").write_text(
                        json.dumps(
                            {
                                "project_name": case_name,
                                "research_area": "ML",
                                "research_question": "Boundary closure?",
                                "current_stage": "experiments",
                                "entrypoints": {"job": cmd_val},
                                "last_updated": "2026-12-17",
                            }
                        ),
                        encoding="utf-8",
                    )
                elif source_kind == "experiment_matrix":
                    (ws / ".research" / "experiment_matrix.yml").write_text(
                        json.dumps(
                            {
                                "experiments": [
                                    {
                                        "id": "exp_boundary",
                                        "status": "completed" if existing else "planned",
                                        "seed": 1,
                                        "command": cmd_val,
                                        "output_path": "results/main.json" if existing else "results/planned.json",
                                    }
                                ]
                            }
                        ),
                        encoding="utf-8",
                    )
                else:
                    (ws / ".research" / "runs" / "exp_01.json").write_text(
                        json.dumps(
                            {
                                "run_id": "exp_01",
                                "execution": {
                                    "status": "completed" if existing else "planned",
                                    "command_or_procedure": cmd_val,
                                },
                                "outputs": [
                                    {"path": "results/main.json", "sha256": _sha(ws / "results" / "main.json")},
                                ],
                            }
                        ),
                        encoding="utf-8",
                    )

                _assert_blocked_all(ws, target_rel, existing=existing, orig_bytes=orig_bytes)
                if decoy_rel is not None:
                    if existing or source_kind != "run_receipt":
                        rc_decoy = cli_check_analysis(
                            [
                                "--project",
                                str(ws),
                                "--data",
                                "data/other.csv",
                                "--results",
                                "results/other.json",
                                "--strict",
                                f"--write-report={decoy_rel}",
                                "--json",
                            ]
                        )
                        assert rc_decoy == 0, f"{case_name} cli wrongly failed decoy {decoy_rel}"
                    else:
                        rep_decoy = verify_analysis(
                            ws,
                            data_paths=[ws / "data" / "other.csv"],
                            result_paths=[ws / "results" / "other.json"],
                            strict=True,
                            write_report=decoy_rel,
                        )
                        assert "write_error" not in rep_decoy, f"{case_name} wrongly blocked decoy {decoy_rel}"
                        assert rep_decoy.get("report_path"), f"{case_name} did not write decoy {decoy_rel}"
                    assert (ws / decoy_rel).is_file()

    # Part B: Extended P1-05..P1-09 edge cases and negative/decoy controls
    ws_ext = tmp_path / "ext_boundaries"
    _setup_ws(ws_ext)
    (ws_ext / "scripts" / "train.py").write_text("print('train')\n", encoding="utf-8")
    (ws_ext / "scripts" / "r_script.R").write_text("cat('r')\n", encoding="utf-8")
    (ws_ext / "scripts" / "o'neill_fit.py").write_text("print('oneill')\n", encoding="utf-8")
    (ws_ext / "configs" / "d'arcy;v2.yml").write_text("mode: ap\n", encoding="utf-8")

    decoys = [
        Path("outputs/r_decoy_args.csv"),
        Path("outputs/r_decoy_pos.csv"),
        Path("outputs/r_decoy_dd.csv"),
        Path("outputs/fold_i_3.csv"),
        Path("outputs/fold_c_3.csv"),
        Path("outputs/lr_0.50.csv"),
        Path("outputs/loop_03.csv"),
        Path("outputs/sp_te.csv"),
        Path("outputs/att.csv,"),
        Path("outputs/decoy_post_interp_dd.csv"),
        Path("outputs/decoy_py_dd.csv"),
        Path("configs/cmd"),
    ]
    for d in decoys:
        (ws_ext / d).write_text(f"# decoy {d}\n", encoding="utf-8")

    (ws_ext / ".research" / "project_manifest.yml").write_text(
        json.dumps(
            {
                "project_name": "p105-p109-extended",
                "research_area": "ML",
                "research_question": "Extended boundary closures and decoys?",
                "current_stage": "experiments",
                "entrypoints": {
                    "r_mixed": 'Rscript --vanilla -e"a <- 1" --expr="write.csv(a, \'outputs/r_expr2.csv\')" -e "write.csv(a, \'outputs/r_e3.csv\')"',
                    "r_sq_rep": 'Rscript -e\'a <- 1\' -e\'write.csv(a, "outputs/r_sq_rep.csv")\'',
                    "r_args_decoy": 'Rscript -e "a <- 1" --args -e "write.csv(a, \'outputs/r_decoy_args.csv\')"',
                    "r_pos_decoy": 'Rscript -e "a <- 1" scripts/r_script.R -e "write.csv(a, \'outputs/r_decoy_pos.csv\')"',
                    "r_dd_decoy": 'Rscript -e "a <- 1" -- -e "write.csv(a, \'outputs/r_decoy_dd.csv\')"',
                    "fstr_int": "python -c \"k = 3; open(f'outputs/fold_i_{k:02d}.csv', 'w')\"",
                    "fstr_conv": "python -c \"k = 3; open(f'outputs/fold_c_{k!s:0>2}.csv', 'w')\"",
                    "fstr_float": "python -c \"lr = 0.05; open(f'outputs/lr_{lr:.2f}.csv', 'w')\"",
                    "for_range": "python -c \"for i in range(3): open(f'outputs/loop_{i:02d}.csv', 'w')\"",
                    "for_tuple": "python -c \"for sp in ('tr', 'va'): open(f'outputs/sp_{sp}.csv', 'w')\"",
                    "purged_reassign": "python -c \"k = 3; k = unknown(); open(f'outputs/purged_{k:02d}.csv', 'w')\"",
                    "purged_loop": "python -c \"k = 3\nfor k in unknown_seq:\n    open(f'outputs/loop_p_{k:02d}.csv', 'w')\"",
                    "huge_range_no_crash": "python -c \"for i in range(100000000000000000000): open(f'outputs/huge_rng_{i}.csv', 'w')\"",
                    "huge_arith_no_crash": f"python -c \"n = {'9' * 400}; x = n * 1.0; s = str(n); open(f'outputs/huge_arith_{{s}}.csv', 'w')\"",
                    "aug_overflow_no_crash": f"python -c \"n = 1; n += {'9' * 400}; open(f'outputs/huge_aug_{{n}}.csv', 'w')\"",
                    "partial_glob_fmt": "python -c \"tag = f'{unk}.tmp'; open(f'outputs/pglob_{tag:>8}.csv', 'w')\"",
                    "del_purge": "python -c \"k = 3; del k; open(f'outputs/del_{k:02d}.csv', 'w')\"",
                    "if_bool_int": "python -c \"k = True\nif cond:\n    k = 1\nopen(f'outputs/ifbi_{k}.csv', 'w')\"",
                    "py_bc_sq": 'python -Bc\'open("outputs/att_bc.csv", "w")\'',
                    "py_uc_nospace": 'python -uc\'open("outputs/att_nospace.csv","w")\'',
                    "bash_lc_sq": 'bash -lc\'python -c "open(\\"outputs/bash_lc_sq.csv\\", \\"w\\")"\'',
                    "ap_safe": "python scripts/o'neill_fit.py --config=configs/d'arcy;v2.yml",
                    "timeout_dd_r": "timeout 5 -- Rscript -e \"write.csv(df, 'outputs/timeout_dd.csv')\"",
                    "nested_dd": "env -- uv run -p 3.11 -- python -c \"open('outputs/nested_dd.csv', 'w')\"",
                    "uv_dd_script": 'uv run -- python scripts/train.py -c "configs/uv cfg.yml"',
                    "post_interp_dd": "python -c \"print('ok')\" -- -c \"open('outputs/decoy_post_interp_dd.csv', 'w')\"",
                    "post_py_dd": "uv run -- python -- -c \"open('outputs/decoy_py_dd.csv', 'w')\"",
                    "cmd_k_r": 'cmd /k Rscript -e "a <- 1" -e "write.csv(a, \'outputs/cmd_k_r.csv\')"',
                    "ps_tail_str": 'powershell -NoProfile -Command python -c "open(\'outputs/ps_tail.csv\', \'w\')"',
                    "pwsh_tail_list": ["pwsh", "-c", "python", "-c", "open('outputs/pwsh_tail_list.csv', 'w')"],
                    "ps_amp_list": ["powershell", "-Command", "&", "python", "-c", "open('outputs/ps_amp_list.csv', 'w')"],
                    "cmd_q_exe": 'cmd /c "C:\\\\Program Files\\\\Python\\\\python.exe" -c "open(\'outputs/cmd_qexe.csv\', \'w\')"',
                    "cmd_q_single": 'cmd /c "python -c \\"open(\'outputs/cmd_quoted.csv\', \'w\')\\""',
                    "cmd_script_c": 'cmd /c scripts/train.py -c "configs/cmd cfg2.yml"',
                },
                "last_updated": "2026-12-17",
            }
        ),
        encoding="utf-8",
    )

    for blocked_rel in (
        Path("outputs/r_expr2.csv"),
        Path("outputs/r_e3.csv"),
        Path("outputs/r_sq_rep.csv"),
        Path("outputs/fold_i_03.csv"),
        Path("outputs/fold_c_03.csv"),
        Path("outputs/lr_0.05.csv"),
        Path("outputs/loop_00.csv"),
        Path("outputs/loop_01.csv"),
        Path("outputs/loop_02.csv"),
        Path("outputs/sp_tr.csv"),
        Path("outputs/sp_va.csv"),
        Path("outputs/purged_07.csv"),
        Path("outputs/loop_p_09.csv"),
        Path("outputs/huge_rng_5.csv"),
        Path("outputs/huge_arith_99.csv"),
        Path("outputs/huge_aug_99.csv"),
        Path("outputs/pglob_x.csv"),
        Path("outputs/del_09.csv"),
        Path("outputs/ifbi_1.csv"),
        Path("outputs/ifbi_True.csv"),
        Path("outputs/att_bc.csv"),
        Path("outputs/att_nospace.csv"),
        Path("outputs/bash_lc_sq.csv"),
        Path("scripts/o'neill_fit.py"),
        Path("configs/d'arcy;v2.yml"),
        Path("outputs/timeout_dd.csv"),
        Path("outputs/nested_dd.csv"),
        Path("configs/uv cfg.yml"),
        Path("outputs/cmd_k_r.csv"),
        Path("outputs/ps_tail.csv"),
        Path("outputs/pwsh_tail_list.csv"),
        Path("outputs/ps_amp_list.csv"),
        Path("outputs/cmd_qexe.csv"),
        Path("outputs/cmd_quoted.csv"),
        Path("configs/cmd cfg2.yml"),
    ):
        rep_b = verify_analysis(
            ws_ext,
            data_paths=[ws_ext / "data" / "other.csv"],
            result_paths=[ws_ext / "results" / "other.json"],
            strict=True,
            write_report=blocked_rel,
        )
        assert rep_b["ok"] is False, f"expected refusal for {blocked_rel}"
        assert "Refused overwriting" in rep_b.get("write_error", "")

    for allowed_rel in (*decoys, Path(".research/analysis_audit.json")):
        rc_a = cli_check_analysis(
            [
                "--project",
                str(ws_ext),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={allowed_rel}",
                "--json",
            ]
        )
        assert rc_a == 0, f"expected writable path {allowed_rel} to succeed"
        assert (ws_ext / allowed_rel).is_file()


def _setup_v1129_ws(ws: Path) -> None:
    """Create standard v1.12.9 fixture workspace for Astra R2 closure tests."""
    (ws / "data").mkdir(parents=True)
    (ws / "results").mkdir(parents=True)
    (ws / "configs").mkdir(parents=True)
    (ws / "scripts").mkdir(parents=True)
    (ws / "outputs").mkdir(parents=True)
    (ws / ".research" / "runs").mkdir(parents=True)
    (ws / "data" / "splits.csv").write_text(
        "id,split,val\nS1,train,1\nS2,train,2\nS3,test,3\n", encoding="utf-8"
    )
    (ws / "data" / "other.csv").write_text(
        "id,split,val\nO1,train,4\nO2,train,5\nO3,test,6\n", encoding="utf-8"
    )
    (ws / "results" / "main.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.88}}), encoding="utf-8"
    )
    (ws / "results" / "other.json").write_text(
        json.dumps({"n": 3, "metrics": {"auc": 0.81}}), encoding="utf-8"
    )
    (ws / ".research" / "data_dictionary.yml").write_text(
        "datasets:\n  - path: data/splits.csv\n", encoding="utf-8"
    )


def _assert_v1129_paths(
    ws: Path,
    protected_targets: list[Path],
    writable_decoys: list[Path],
) -> None:
    """Assert every protected target refuses overwrite and every decoy writes cleanly."""
    from research_hub.analysis_verifier import cli_check_analysis

    for prot in protected_targets:
        rep_p = verify_analysis(
            ws,
            data_paths=[ws / "data" / "other.csv"],
            result_paths=[ws / "results" / "other.json"],
            strict=True,
            write_report=prot,
        )
        assert rep_p["ok"] is False, f"expected refusal for {prot}"
        assert "Refused overwriting" in rep_p.get("write_error", "")

    for allowed_rel in writable_decoys:
        rc_a = cli_check_analysis(
            [
                "--project",
                str(ws),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={allowed_rel}",
                "--json",
            ]
        )
        assert rc_a == 0, f"expected writable path {allowed_rel} to succeed"
        assert (ws / allowed_rel).is_file()


def test_write_report_v1129_astra_r2_matrix(tmp_path: Path) -> None:
    """Verify v1.12.9 Astra Round 2 matrix across sources x existing/future x API/CLI."""
    import research_hub.cli as cli_mod
    from research_hub.analysis_verifier import cli_check_analysis

    def _sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    def _assert_blocked_all(ws: Path, rel: Path, *, existing: bool, orig_bytes: bytes | None = None) -> None:
        target = ws / rel
        rep = verify_analysis(
            ws,
            data_paths=[ws / "data" / "other.csv"],
            result_paths=[ws / "results" / "other.json"],
            strict=True,
            write_report=rel,
        )
        assert rep["ok"] is False, f"verify_analysis did not block {rel}"
        assert "Refused overwriting" in rep.get("write_error", "")
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

        rc_cli = cli_mod.main(
            [
                "context",
                "check-analysis",
                "--project",
                str(ws),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_cli == 1, f"cli_mod did not block {rel}"
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

        rc_sub = cli_check_analysis(
            [
                "--project",
                str(ws),
                "--data",
                "data/other.csv",
                "--results",
                "results/other.json",
                "--strict",
                f"--write-report={rel}",
                "--json",
            ]
        )
        assert rc_sub == 1, f"cli_check_analysis did not block {rel}"
        if existing:
            assert target.read_bytes() == orig_bytes
        else:
            assert not target.exists()

    # Part A: Representative existing-vs-future & multi-source matrix across all 5 findings
    cmd_wide = "python -c \"open(f'outputs/a_{1:" + "0" * 4400 + "2d}.csv', 'w')\""
    cmd_brk = (
        "python -c \"for i in range(5):\n"
        "    if i == 2:\n"
        "        break\n"
        "    open(f'outputs/brk_{i}.csv', 'w')\n"
        "open(f'outputs/brk_post_{i}.csv', 'w')\""
    )
    cmd_frac = "python -c \"r = 1 / 2; open(f'outputs/frac_{r:.2f}.csv', 'w')\""
    cmd_p2b_mid = r"python scripts/train.py --out=outputs/p2b\ mid\ leaf.csv"

    matrix_cases: list[tuple[str, str | list[str], Path, Path | None]] = [
        ("wide_4401_str", cmd_wide, Path("outputs/a_01.csv"), Path("outputs/a_1.csv")),
        ("wide_4401_list", ["python", "-c", "open(f'outputs/a_{1:" + "0" * 4400 + "2d}.csv', 'w')"], Path("outputs/a_01.csv"), Path("outputs/a_1.csv")),
        ("loop_break_str", cmd_brk, Path("outputs/brk_post_2.csv"), Path("outputs/brk_post_4.csv")),
        ("fraction_div_str", cmd_frac, Path("outputs/frac_0.50.csv"), Path("outputs/frac_0.csv")),
        ("p2b_mid_str", cmd_p2b_mid, Path("outputs/p2b mid leaf.csv"), Path("mid")),
    ]

    for case_name, cmd_val, target_rel, decoy_rel in matrix_cases:
        for existing in (True, False):
            for source_kind in ("manifest", "experiment_matrix", "run_receipt"):
                ws = tmp_path / f"{case_name}_{'ex' if existing else 'fut'}_{source_kind}"
                _setup_v1129_ws(ws)
                (ws / "scripts" / "train.py").write_text("print('train')\n", encoding="utf-8")
                orig_bytes: bytes | None = None
                if existing:
                    orig_bytes = b"col,val\nsentinel,1129\n"
                    (ws / target_rel).write_bytes(orig_bytes)
                if decoy_rel is not None:
                    (ws / decoy_rel).write_text("# decoy\n", encoding="utf-8")

                if source_kind == "manifest":
                    (ws / ".research" / "project_manifest.yml").write_text(
                        json.dumps(
                            {
                                "project_name": case_name,
                                "research_area": "ML",
                                "research_question": "Astra R2 closure?",
                                "current_stage": "experiments",
                                "entrypoints": {"job": cmd_val},
                                "last_updated": "2026-12-17",
                            }
                        ),
                        encoding="utf-8",
                    )
                elif source_kind == "experiment_matrix":
                    (ws / ".research" / "experiment_matrix.yml").write_text(
                        json.dumps(
                            {
                                "experiments": [
                                    {
                                        "id": "exp_r2",
                                        "status": "completed" if existing else "planned",
                                        "seed": 1,
                                        "command": cmd_val,
                                        "output_path": "results/main.json" if existing else "results/planned.json",
                                    }
                                ]
                            }
                        ),
                        encoding="utf-8",
                    )
                else:
                    (ws / ".research" / "runs" / "exp_01.json").write_text(
                        json.dumps(
                            {
                                "run_id": "exp_01",
                                "execution": {
                                    "status": "completed" if existing else "planned",
                                    "command_or_procedure": cmd_val,
                                },
                                "outputs": [
                                    {"path": "results/main.json", "sha256": _sha(ws / "results" / "main.json")},
                                ],
                            }
                        ),
                        encoding="utf-8",
                    )

                _assert_blocked_all(ws, target_rel, existing=existing, orig_bytes=orig_bytes)
                if decoy_rel is not None:
                    if existing or source_kind != "run_receipt":
                        rc_decoy = cli_check_analysis(
                            [
                                "--project",
                                str(ws),
                                "--data",
                                "data/other.csv",
                                "--results",
                                "results/other.json",
                                "--strict",
                                f"--write-report={decoy_rel}",
                                "--json",
                            ]
                        )
                        assert rc_decoy == 0, f"{case_name} wrongly failed decoy {decoy_rel}"
                    else:
                        rep_decoy = verify_analysis(
                            ws,
                            data_paths=[ws / "data" / "other.csv"],
                            result_paths=[ws / "results" / "other.json"],
                            strict=True,
                            write_report=decoy_rel,
                        )
                        assert "write_error" not in rep_decoy, f"{case_name} wrongly blocked decoy {decoy_rel}"
                        assert rep_decoy.get("report_path")
                    assert (ws / decoy_rel).is_file()

def test_write_report_v1129_astra_r2_ast_and_loops(tmp_path: Path) -> None:
    """Verify v1.12.9 AST format width, loop control flow, Path compare, and float div closures."""
    ws_ast = tmp_path / "astra_r2_ast"
    _setup_v1129_ws(ws_ast)

    writable_decoys = [
        Path("outputs/a_1.csv"),
        Path("outputs/brk_2.csv"),
        Path("outputs/brk_3.csv"),
        Path("outputs/brk_4.csv"),
        Path("outputs/brk_else.csv"),
        Path("outputs/brk_post_4.csv"),
        Path("outputs/cont_1.csv"),
        Path("outputs/cont_3.csv"),
        Path("outputs/ifloop_even_1.csv"),
        Path("outputs/ifloop_odd_0.csv"),
        Path("outputs/ifloop_odd_2.csv"),
        Path("outputs/inner_0_1.csv"),
        Path("outputs/inner_1_1.csv"),
        Path("outputs/tis1_0.csv"),
        Path("outputs/tis1_1.csv"),
        Path("outputs/tisT_0.csv"),
        Path("outputs/frac_0.csv"),
    ]
    for d in writable_decoys:
        (ws_ast / d).write_text(f"# decoy {d}\n", encoding="utf-8")

    (ws_ast / ".research" / "project_manifest.yml").write_text(
        json.dumps(
            {
                "project_name": "v1129-astra-r2-ast",
                "research_area": "ML",
                "research_question": "Are AST wide format, loop control-flow, Path, and div cases closed?",
                "current_stage": "experiments",
                "entrypoints": {
                    # 1. wide >4300 digits
                    "wide_4401": "python -c \"open(f'outputs/a_{1:" + "0" * 4400 + "2d}.csv', 'w')\"",
                    "wide_overflow_safe": "python -c \"open(f'outputs/wide_ovf_{1:" + "9" * 4401 + "d}.csv', 'w')\"",
                    # 2. break / nobreak / continue / ifloop / unknown-cond-break / True is not 1
                    "loop_break": (
                        "python -c \"for i in range(5):\n"
                        "    if i == 2:\n"
                        "        break\n"
                        "    open(f'outputs/brk_{i}.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/brk_else.csv', 'w')\n"
                        "open(f'outputs/brk_post_{i}.csv', 'w')\""
                    ),
                    "loop_nobreak": (
                        "python -c \"for i in range(3):\n"
                        "    if i == 9:\n"
                        "        break\n"
                        "    open(f'outputs/nobrk_{i}.csv', 'w')\n"
                        "else:\n"
                        "    open(f'outputs/nobrk_else_{i}.csv', 'w')\""
                    ),
                    "loop_continue": (
                        "python -c \"for i in range(4):\n"
                        "    if i == 1 or i == 3:\n"
                        "        continue\n"
                        "    open(f'outputs/cont_{i}.csv', 'w')\""
                    ),
                    "loop_ifloop": (
                        "python -c \"for i in range(3):\n"
                        "    if i % 2 == 0 and not (i is None):\n"
                        "        open(f'outputs/ifloop_even_{i}.csv', 'w')\n"
                        "    else:\n"
                        "        open(f'outputs/ifloop_odd_{i}.csv', 'w')\""
                    ),
                    "loop_inner_break": (
                        "python -c \"for i in range(2):\n"
                        "    for j in range(3):\n"
                        "        if j in (1, 2):\n"
                        "            break\n"
                        "        open(f'outputs/inner_{i}_{j}.csv', 'w')\n"
                        "    open(f'outputs/outer_{i}.csv', 'w')\""
                    ),
                    "loop_unknown_cond_break": (
                        "python -c \"last_i = -1\n"
                        "for i in range(3):\n"
                        "    if unk_flag:\n"
                        "        break\n"
                        "    last_i = i\n"
                        "    open(f'outputs/ubrk_{i}.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/ubrk_else.csv', 'w')\n"
                        "open(f'outputs/ubrk_post_{i}_{last_i}.csv', 'w')\""
                    ),
                    "bool_is_not_int": (
                        "python -c \"x = True\n"
                        "for i in range(2):\n"
                        "    if x is 1:\n"
                        "        open(f'outputs/tis1_{i}.csv', 'w')\n"
                        "    if x is True and i == 1:\n"
                        "        open(f'outputs/tisT_{i}.csv', 'w')\""
                    ),
                    "loop_uncertain_cont_pre": (
                        "python -c \"k = 0\n"
                        "for i in range(3):\n"
                        "    if unk_flag:\n"
                        "        continue\n"
                        "    k += 1\n"
                        "    open(f'outputs/item_{i}_{k}.csv', 'w')\""
                    ),
                    "loop_uncertain_cont_post": (
                        "python -c \"m = 0\n"
                        "for i in range(3):\n"
                        "    if i == 0 and unk_flag:\n"
                        "        continue\n"
                        "    open(f'outputs/pitem_{i}_{m}.csv', 'w')\n"
                        "    m += 1\""
                    ),
                    "path_cmp_not_str": (
                        "python -c \"from pathlib import Path\n"
                        "p = Path('outputs/p_cmp')\n"
                        "q = p / 'sub.csv'\n"
                        "if q == 'outputs/p_cmp/sub.csv':\n"
                        "    open('outputs/path_cmp_if.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/path_cmp_real.csv', 'w')\n"
                        "if str(q) == 'outputs/p_cmp/sub.csv':\n"
                        "    open('outputs/path_str_true.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/path_str_dead.csv', 'w')\""
                    ),
                    # 3. fraction 1/2 & /= & Path /= preserved
                    "frac_assign": "python -c \"r = 1 / 2; open(f'outputs/frac_{r:.2f}.csv', 'w')\"",
                    "frac_augdiv": "python -c \"r = 1; r /= 2; open(f'outputs/augdiv_{r:.2f}.csv', 'w')\"",
                    "frac_inline": "python -c \"open(f'outputs/inlinediv_{3 / 2:.1f}.csv', 'w')\"",
                    "frac_divzero": "python -c \"r = 1 / 0; open(f'outputs/div0_{r}.csv', 'w')\"",
                    "path_augdiv": "python -c \"from pathlib import Path; p = Path('outputs/aug_sub'); p /= 'path_aug.csv'; p.write_text('ok')\"",
                },
                "last_updated": "2026-12-17",
            }
        ),
        encoding="utf-8",
    )

    protected_ast = [
        Path("outputs/a_01.csv"),
        Path("outputs/wide_ovf_1.csv"),
        Path("outputs/brk_0.csv"),
        Path("outputs/brk_1.csv"),
        Path("outputs/brk_post_2.csv"),
        Path("outputs/nobrk_0.csv"),
        Path("outputs/nobrk_1.csv"),
        Path("outputs/nobrk_2.csv"),
        Path("outputs/nobrk_else_2.csv"),
        Path("outputs/cont_0.csv"),
        Path("outputs/cont_2.csv"),
        Path("outputs/ifloop_even_0.csv"),
        Path("outputs/ifloop_odd_1.csv"),
        Path("outputs/ifloop_even_2.csv"),
        Path("outputs/inner_0_0.csv"),
        Path("outputs/inner_1_0.csv"),
        Path("outputs/outer_0.csv"),
        Path("outputs/outer_1.csv"),
        Path("outputs/ubrk_0.csv"),
        Path("outputs/ubrk_1.csv"),
        Path("outputs/ubrk_2.csv"),
        Path("outputs/ubrk_else.csv"),
        Path("outputs/ubrk_post_1_0.csv"),
        Path("outputs/ubrk_post_2_1.csv"),
        Path("outputs/tisT_1.csv"),
        Path("outputs/item_0_1.csv"),
        Path("outputs/item_1_1.csv"),
        Path("outputs/item_1_2.csv"),
        Path("outputs/item_2_2.csv"),
        Path("outputs/item_2_3.csv"),
        Path("outputs/pitem_0_0.csv"),
        Path("outputs/pitem_1_0.csv"),
        Path("outputs/pitem_2_1.csv"),
        Path("outputs/path_cmp_real.csv"),
        Path("outputs/path_str_true.csv"),
        Path("outputs/path_str_dead.csv"),
        Path("outputs/frac_0.50.csv"),
        Path("outputs/augdiv_0.50.csv"),
        Path("outputs/inlinediv_1.5.csv"),
        Path("outputs/div0_0.csv"),
        Path("outputs/aug_sub/path_aug.csv"),
    ]
    _assert_v1129_paths(ws_ast, protected_ast, [*writable_decoys, Path(".research/analysis_audit.json")])


def test_write_report_v1129_astra_r2_user_args_and_p2b(tmp_path: Path) -> None:
    """Verify v1.12.9 user_args, Pass-1 single-quoted spans, and P2B backslash closures."""
    ws_tok = tmp_path / "astra_r2_tok"
    _setup_v1129_ws(ws_tok)
    (ws_tok / "scripts" / "train.py").write_text("print('train')\n", encoding="utf-8")
    (ws_tok / "scripts" / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (ws_tok / "scripts" / "job.R").write_text("cat('job')\n", encoding="utf-8")
    (ws_tok / "scripts" / "sub.py").write_text("print('sub')\n", encoding="utf-8")
    (ws_tok / "'alpha.py").write_text("print('alpha')\n", encoding="utf-8")
    (ws_tok / "beta'.py").write_text("print('beta')\n", encoding="utf-8")
    (ws_tok / "configs" / "ap_mid.yml").write_text("mode: ap\n", encoding="utf-8")
    (ws_tok / "configs" / "trail_next.yml").write_text("mode: trail\n", encoding="utf-8")
    (ws_tok / "outputs" / "win_trail").mkdir(parents=True)
    (ws_tok / "outputs" / "win_trail" / "metrics.json").write_text(
        json.dumps({"n": 3, "metrics": {"acc": 0.92}}), encoding="utf-8"
    )
    (ws_tok / "sub").mkdir(parents=True)

    writable_existing_decoys = [
        # Fix 4 decoys: R-outerSQ / R-outerDQ / R-argv across --args / scripts/job.R / --
        Path("outputs/decoy_rsq_split_args.csv"),
        Path("outputs/decoy_rsq_split_script.csv"),
        Path("outputs/decoy_rsq_split_dd.csv"),
        Path("outputs/decoy_rsq_emb_args.csv"),
        Path("outputs/decoy_rsq_emb_script.csv"),
        Path("outputs/decoy_rsq_emb_dd.csv"),
        Path("outputs/decoy_rsq_py_args.csv"),
        Path("outputs/decoy_rsq_py_script.csv"),
        Path("outputs/decoy_rsq_py_dd.csv"),
        Path("outputs/decoy_rsq_flag_args.csv"),
        Path("outputs/decoy_rsq_flag_script.csv"),
        Path("outputs/decoy_rsq_flag_dd.csv"),
        Path("outputs/decoyB.csv"),
        Path("outputs/decoyB2.csv"),
        Path("outputs/decoy_rdq_args.csv"),
        Path("outputs/decoy_rdq_script.csv"),
        Path("outputs/decoy_rdq_dd.csv"),
        Path("outputs/decoy_rargv_args.csv"),
        Path("outputs/decoy_rargv_script.csv"),
        Path("outputs/decoy_rargv_dd.csv"),
        # Fix 4 decoys: bash-end / python-end / =-flag in user_args & after --
        Path("outputs/decoy_bash_script.csv"),
        Path("outputs/decoy_bash_dd.csv"),
        Path("outputs/decoy_bash_argv.csv"),
        Path("outputs/decoy_py_script.csv"),
        Path("outputs/decoy_py_mod.csv"),
        Path("outputs/decoy_py_dd.csv"),
        Path("outputs/decoy_py_argv.csv"),
        Path("outputs/decoyA1.csv"),
        Path("outputs/decoyA2.csv"),
        Path("outputs/decoyA3.csv"),
        # Fix 5 decoys
        Path("mid"),
        Path("sub/mid"),
        Path("sub/leaf.csv"),
        Path("a"),
        Path("b"),
    ]
    for d in writable_existing_decoys:
        (ws_tok / d).write_text(f"# decoy {d}\n", encoding="utf-8")

    writable_uncreated_decoys = [
        Path("outputs/p2b/decoy_prefix.json"),
        Path("outputs/p2b_chain/decoy_chain.json"),
        Path("outputs/p2b_leaf/decoy_leaf_prefix.json"),
    ]

    cmd_root_apostrophes = subprocess.list2cmdline(
        ["python", "'alpha.py", "--config=configs/ap_mid.yml", "beta'.py"]
    )
    cmd_win_trail = subprocess.list2cmdline(
        ["python", "scripts/train.py", "--out-dir", "outputs/win_trail\\", "--config=configs/trail_next.yml"]
    )

    (ws_tok / ".research" / "project_manifest.yml").write_text(
        json.dumps(
            {
                "project_name": "v1129-astra-r2-tok",
                "research_area": "ML",
                "research_question": "Are user_args single-quoted spans and P2B backslash chains closed?",
                "current_stage": "experiments",
                "entrypoints": {
                    "r_sq_split_args": "Rscript --args 'write.csv(df, \"outputs/decoy_rsq_split_args.csv\")'",
                    "r_sq_split_script": "Rscript scripts/job.R 'write.csv(df, \"outputs/decoy_rsq_split_script.csv\")'",
                    "r_sq_split_dd": "Rscript -- 'write.csv(df, \"outputs/decoy_rsq_split_dd.csv\")'",
                    "r_sq_emb_args": "Rscript --args 'open(\"outputs/decoy_rsq_emb_args.csv\", \"w\")'",
                    "r_sq_emb_script": "Rscript scripts/job.R 'open(\"outputs/decoy_rsq_emb_script.csv\", \"w\")'",
                    "r_sq_emb_dd": "Rscript -- 'open(\"outputs/decoy_rsq_emb_dd.csv\", \"w\")'",
                    "r_sq_py_args": "Rscript --args 'python -c \"open(\\\"outputs/decoy_rsq_py_args.csv\\\", \\\"w\\\")\"'",
                    "r_sq_py_script": "Rscript scripts/job.R 'python -c \"open(\\\"outputs/decoy_rsq_py_script.csv\\\", \\\"w\\\")\"'",
                    "r_sq_py_dd": "Rscript -- 'python -c \"open(\\\"outputs/decoy_rsq_py_dd.csv\\\", \\\"w\\\")\"'",
                    "r_sq_flag_args": "Rscript --args 'python scripts/sub.py --out=\"outputs/decoy_rsq_flag_args.csv\"'",
                    "r_sq_flag_script": "Rscript scripts/job.R 'python scripts/sub.py --out=\"outputs/decoy_rsq_flag_script.csv\"'",
                    "r_sq_flag_dd": "Rscript -- 'python scripts/sub.py --out=\"outputs/decoy_rsq_flag_dd.csv\"'",
                    "r_sq_sub_trail_flag": "Rscript --args 'python scripts/sub.py --out=\"outputs/decoyB.csv\" --foo=1'",
                    "r_sq_split_trail_flag": "Rscript --args 'write.csv(df, \"outputs/decoyB2.csv\") --foo=1'",
                    "env_sq_sub_ctrl": "env 'python scripts/sub.py --out=\"outputs/env_sq_ctrl.csv\" --foo=1'",
                    "r_dq_args": 'Rscript --args "python -c \\"open(\'outputs/decoy_rdq_args.csv\', \'w\')\\""',
                    "r_dq_script": 'Rscript scripts/job.R "python -c \\"open(\'outputs/decoy_rdq_script.csv\', \'w\')\\""',
                    "r_dq_dd": 'Rscript -- "python -c \\"open(\'outputs/decoy_rdq_dd.csv\', \'w\')\\""',
                    "r_argv_args": ["Rscript", "--args", "python -c \"open('outputs/decoy_rargv_args.csv', 'w')\""],
                    "r_argv_script": ["Rscript", "scripts/job.R", "python -c \"open('outputs/decoy_rargv_script.csv', 'w')\""],
                    "r_argv_dd": ["Rscript", "--", "python -c \"open('outputs/decoy_rargv_dd.csv', 'w')\""],
                    "bash_end_script": 'bash scripts/run.sh "python -c \\"open(\'outputs/decoy_bash_script.csv\', \'w\')\\""',
                    "bash_end_dd": 'bash -- "python -c \\"open(\'outputs/decoy_bash_dd.csv\', \'w\')\\""',
                    "bash_end_argv": ["bash", "scripts/run.sh", "python -c \"open('outputs/decoy_bash_argv.csv', 'w')\""],
                    "bash_control": 'bash -c "python -c \\"open(\'outputs/bash_ctrl.csv\', \'w\')\\""',
                    "python_end_script": 'python scripts/train.py "python -c \\"open(\'outputs/decoy_py_script.csv\', \'w\')\\""',
                    "python_end_mod": 'python -m pkg.mod "python -c \\"open(\'outputs/decoy_py_mod.csv\', \'w\')\\""',
                    "python_end_dd": 'python -- "python -c \\"open(\'outputs/decoy_py_dd.csv\', \'w\')\\""',
                    "python_end_argv": ["python", "scripts/train.py", "python -c \"open('outputs/decoy_py_argv.csv', 'w')\""],
                    "eq_note_user_str": 'python scripts/train.py --note="python -c \\"open(\'outputs/decoyA1.csv\', \'w\')\\""',
                    "eq_note_user_list": ["python", "scripts/train.py", "--note=python -c \"open('outputs/decoyA2.csv', 'w')\""],
                    "eq_cmd_dd_list": ["python", "--", "--cmd=python -c \"open('outputs/decoyA3.csv', 'w')\""],
                    "eq_cmd_wrapper_ctrl": 'env --command="python -c \\"open(\'outputs/env_cmd_ctrl.csv\', \'w\')\\""',
                    "python_end_control": "python -c \"open('outputs/py_ctrl.csv', 'w')\"",
                    "r_control": 'Rscript -e "write.csv(df, \'outputs/r_ctrl.csv\')"',
                    "cmd_root_apostrophes": cmd_root_apostrophes,
                    "p2b_middle": r"python scripts/train.py --out=outputs/p2b\ sub/mid\ leaf.csv",
                    "p2b_chain": r"python outputs/p2b_chain\ a\ b\ c.py",
                    "p2b_existing_leaf": r"python outputs/p2b_leaf\ sub/leaf.csv",
                    "win_trail": cmd_win_trail,
                },
                "last_updated": "2026-12-17",
            }
        ),
        encoding="utf-8",
    )

    protected_tok = [
        Path("outputs/bash_ctrl.csv"),
        Path("outputs/py_ctrl.csv"),
        Path("outputs/r_ctrl.csv"),
        Path("outputs/env_cmd_ctrl.csv"),
        Path("outputs/env_sq_ctrl.csv"),
        Path("'alpha.py"),
        Path("beta'.py"),
        Path("configs/ap_mid.yml"),
        Path("scripts/job.R"),
        Path("scripts/run.sh"),
        Path("scripts/train.py"),
        Path("outputs/p2b sub/mid leaf.csv"),
        Path("outputs/p2b_chain a b c.py"),
        Path("outputs/p2b_leaf sub/leaf.csv"),
        Path("outputs/win_trail/metrics.json"),
        Path("outputs/win_trail/new.json"),
        Path("configs/trail_next.yml"),
    ]
    _assert_v1129_paths(ws_tok, protected_tok, [*writable_existing_decoys, *writable_uncreated_decoys])


def test_write_report_v11210_path_str_and_display_literals(tmp_path: Path) -> None:
    """Close P1-R2-01 (str(Path)/os.path.join branch preservation) and P2-R2-01 (display-only literals)."""
    ws = tmp_path / "v11210_r2"
    _setup_v1129_ws(ws)

    protected = [
        Path("outputs/str_alias_if.csv"),
        Path("outputs/str_alias_else.csv"),
        Path("outputs/fstr_if.csv"),
        Path("outputs/fstr_else.csv"),
        Path("outputs/in_slash_if.csv"),
        Path("outputs/in_slash_else.csv"),
        Path("outputs/osjoin_if.csv"),
        Path("outputs/osjoin_else.csv"),
        Path("outputs/plain_str_true.csv"),
        Path("outputs/p_cmp/via_var.csv"),
        Path("outputs/print_real_read.csv"),
        Path("outputs/print_real_file.log"),
    ]
    decoys = [
        Path("outputs/plain_str_dead.csv"),
        Path("outputs/decoy_print.csv"),
        Path("outputs/decoy_fprint.csv"),
        Path("outputs/decoy_cat.csv"),
        Path("outputs/decoy_log.csv"),
        Path("outputs/decoy_warn.csv"),
    ]
    (ws / "outputs" / "p_cmp").mkdir(parents=True)
    for rel in [*protected, *decoys]:
        (ws / rel).write_text("# sample\n", encoding="utf-8")

    (ws / ".research" / "project_manifest.yml").write_text(
        json.dumps(
            {
                "project_name": "v11210-path-str-display",
                "research_area": "ML",
                "research_question": "Are str(Path) comparisons cross-platform safe and print literals ignored?",
                "current_stage": "experiments",
                "entrypoints": {
                    "str_alias": (
                        "python -c \"from pathlib import Path\n"
                        "q = Path('outputs/p_cmp') / 'via_var.csv'\n"
                        "s = str(q)\n"
                        "open(s, 'w')\n"
                        "if s == 'outputs/p_cmp/via_var.csv':\n"
                        "    open('outputs/str_alias_if.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/str_alias_else.csv', 'w')\""
                    ),
                    "fstr_and_in": (
                        "python -c \"from pathlib import Path\n"
                        "q = Path('outputs/p_cmp') / 'via_var.csv'\n"
                        "if f'{q}' == 'outputs/p_cmp/via_var.csv':\n"
                        "    open('outputs/fstr_if.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/fstr_else.csv', 'w')\n"
                        "if '/' in str(q):\n"
                        "    open('outputs/in_slash_if.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/in_slash_else.csv', 'w')\""
                    ),
                    "os_path_join": (
                        "python -c \"import os\n"
                        "j = os.path.join('outputs/p_cmp', 'via_var.csv')\n"
                        "if j == 'outputs/p_cmp/via_var.csv':\n"
                        "    open('outputs/osjoin_if.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/osjoin_else.csv', 'w')\""
                    ),
                    "plain_str": (
                        "python -c \"u = 'outputs/plain/a.csv'\n"
                        "if u == 'outputs/plain/a.csv':\n"
                        "    open('outputs/plain_str_true.csv', 'w')\n"
                        "else:\n"
                        "    open('outputs/plain_str_dead.csv', 'w')\""
                    ),
                    "display_literals": (
                        "python -c \"import logging, warnings\n"
                        "print('outputs/decoy_print.csv')\n"
                        "tag = 'fprint'\n"
                        "print(f'outputs/decoy_{tag}.csv')\n"
                        "print('outputs/' + 'decoy_cat.csv')\n"
                        "logging.info('outputs/decoy_log.csv')\n"
                        "warnings.warn('outputs/decoy_warn.csv')\n"
                        "print(open('outputs/print_real_read.csv').read())\n"
                        "print('done', file=open('outputs/print_real_file.log', 'w'))\""
                    ),
                },
                "last_updated": "2026-12-18",
            }
        ),
        encoding="utf-8",
    )
    _assert_v1129_paths(ws, protected, [*decoys, Path(".research/analysis_audit.json")])

