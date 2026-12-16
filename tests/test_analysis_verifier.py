"""Tests for Stage 4-6 empirical verifier (`research_hub.analysis_verifier`)."""

from __future__ import annotations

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
    (root / ".research" / "runs" / "exp_01.json").write_text(
        json.dumps({"run_id": "exp_01", "outputs": [{"path": "results/main.json"}]}),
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
