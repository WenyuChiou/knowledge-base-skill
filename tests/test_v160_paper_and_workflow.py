"""v1.6.0 tests for paper_memory, context_cli .paper/ authority, and workflow release/complete."""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from jsonschema import Draft202012Validator

from research_hub.cli import build_parser, main
from research_hub.context_cli import context_audit
from research_hub.paper_memory import (
    check_reciprocity,
    validate_claims_file,
    validate_figures_file,
)
from research_hub.workflow_runtime import (
    _LOCAL_TTY_CONFIRMATION,
    WorkflowContractError,
    _atomic_write_yaml,
    decide_workflow,
    initialize_workflow,
    load_state,
    prepare_external_action,
    prepare_gated_action,
    validate_workflow,
)


REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def _make_docx(path: Path, body_xml: str) -> bytes:
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}</w:body>"
        "</w:document>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    return path.read_bytes()


def test_rejected_claim_residue_in_figures_supports_claims_fails(tmp_path: Path) -> None:
    (tmp_path / "outputs").mkdir()
    fig_png = tmp_path / "outputs" / "fig1.png"
    fig_png.write_bytes(b"\x89PNG\r\n\x1a\n")
    src_csv = tmp_path / "outputs" / "data.csv"
    src_csv.write_text("x,y\n1,2\n", encoding="utf-8")

    claims_path = tmp_path / "claims.yml"
    figures_path = tmp_path / "figures.yml"
    claims_data = {
        "claims": [
            {
                "id": "C1",
                "text": "Active claim",
                "evidence_type": "dataset_output",
                "execution_status": "completed",
                "evidence_artifacts": ["outputs/data.csv"],
                "figure_or_table": ["Fig1"],
                "status": "supported",
            },
            {
                "id": "C2",
                "text": "Editorially removed claim",
                "evidence_artifacts": [],
                "status": "rejected",
            },
        ]
    }
    figures_data = {
        "figures": [
            {
                "id": "Fig1",
                "file": "outputs/fig1.png",
                "figure_sha256": _sha256_bytes(fig_png.read_bytes()),
                "source_data": ["outputs/data.csv"],
                "supports_claims": ["C1", "C2"],
            }
        ]
    }
    claims_path.write_text(yaml.safe_dump(claims_data, sort_keys=False), encoding="utf-8")
    figures_path.write_text(yaml.safe_dump(figures_data, sort_keys=False), encoding="utf-8")

    rec_errs = check_reciprocity(
        claims_path=claims_path,
        claims_data=claims_data,
        figures_path=figures_path,
        figures_data=figures_data,
    )
    assert any("references rejected claim 'C2'" in err for err in rec_errs)

    fig_errs = validate_figures_file(
        figures_path, evidence_root=tmp_path, claims_file=claims_path, strict=True
    )
    assert any("references rejected claim 'C2'" in err for err in fig_errs)

    figures_data["figures"][0]["supports_claims"] = ["C1"]
    figures_path.write_text(yaml.safe_dump(figures_data, sort_keys=False), encoding="utf-8")
    assert (
        validate_figures_file(
            figures_path, evidence_root=tmp_path, claims_file=claims_path, strict=True
        )
        == []
    )


def test_extract_document_text_and_embedded_locator_verification(tmp_path: Path) -> None:
    from research_hub.paper_memory import extract_document_text

    (tmp_path / "outputs").mkdir()
    src_csv = tmp_path / "outputs" / "metrics.csv"
    src_csv.write_text("k,v\nauc,0.9\n", encoding="utf-8")

    # 1. .docx with split XML runs + missing Table 2 check
    docx_path = tmp_path / "paper.docx"
    docx_bytes = _make_docx(
        docx_path,
        "<w:p><w:r><w:t>Results</w:t></w:r></w:p>"
        '<w:p><w:r><w:t xml:space="preserve">Fig</w:t></w:r><w:r><w:t>ure 1: Calibration</w:t></w:r></w:p>',
    )
    extracted = extract_document_text(docx_path)
    assert extracted is not None
    assert "Figure 1: Calibration" in extracted

    # XML entity injection protection returns None
    evil_docx = tmp_path / "evil.docx"
    with zipfile.ZipFile(evil_docx, "w") as zf:
        zf.writestr("word/document.xml", "<!DOCTYPE foo [<!ENTITY xxe 'bad'>]><w:document/>")
    assert extract_document_text(evil_docx) is None

    claims_path = tmp_path / "claims.yml"
    claims_path.write_text(
        yaml.safe_dump(
            {
                "claims": [
                    {
                        "id": "C1",
                        "text": "Model calibrates cleanly.",
                        "evidence_type": "dataset_output",
                        "execution_status": "completed",
                        "evidence_artifacts": ["outputs/metrics.csv"],
                        "figure_or_table": ["Fig1", "Tab2"],
                        "status": "supported",
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    figures_path = tmp_path / "figures.yml"
    figures_path.write_text(
        yaml.safe_dump(
            {
                "figures": [
                    {
                        "id": "Fig1",
                        "file": "embedded-in-manuscript",
                        "document_path": "paper.docx",
                        "document_sha256": _sha256_bytes(docx_bytes),
                        "embedded_locator": "Figure 1",
                        "source_data": ["outputs/metrics.csv"],
                        "supports_claims": ["C1"],
                    }
                ],
                "tables": [
                    {
                        "id": "Tab2",
                        "file": "embedded-in-manuscript",
                        "document_path": "paper.docx",
                        "document_sha256": _sha256_bytes(docx_bytes),
                        "embedded_locator": "Table 2",
                        "source_data": ["outputs/metrics.csv"],
                        "supports_claims": ["C1"],
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    errs = validate_figures_file(
        figures_path, evidence_root=tmp_path, claims_file=claims_path, strict=True
    )
    assert not any("Fig1" in err and "embedded_locator" in err for err in errs)
    assert any("Tab2" in err or "Table 2" in err for err in errs)

    # 2. .tex with \label{fig:arch} deleted -> error
    tex_claims = tmp_path / "tex_claims.yml"
    tex_claims.write_text(
        yaml.safe_dump(
            {
                "claims": [
                    {
                        "id": "C1",
                        "text": "Architecture diagram.",
                        "evidence_type": "dataset_output",
                        "execution_status": "completed",
                        "evidence_artifacts": ["outputs/metrics.csv"],
                        "figure_or_table": ["Fig1"],
                        "status": "supported",
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    tex_path = tmp_path / "manuscript.tex"
    tex_bytes = b"\\section{Methods}\n\\begin{figure}\\label{fig:arch}\\end{figure}\n"
    tex_path.write_bytes(tex_bytes)
    tex_figs = tmp_path / "tex_figures.yml"
    tex_figs.write_text(
        yaml.safe_dump(
            {
                "figures": [
                    {
                        "id": "Fig1",
                        "file": "embedded-in-manuscript",
                        "document_path": "manuscript.tex",
                        "document_sha256": _sha256_bytes(tex_bytes),
                        "embedded_locator": r"\label{fig:arch}",
                        "source_data": ["outputs/metrics.csv"],
                        "supports_claims": ["C1"],
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    assert (
        validate_figures_file(
            tex_figs, evidence_root=tmp_path, claims_file=tex_claims, strict=True
        )
        == []
    )
    # Delete the label and update document_sha256 -> locator check fails!
    tex_bytes_deleted = b"\\section{Methods}\nNo figure here.\n"
    tex_path.write_bytes(tex_bytes_deleted)
    tex_figs.write_text(
        yaml.safe_dump(
            {
                "figures": [
                    {
                        "id": "Fig1",
                        "file": "embedded-in-manuscript",
                        "document_path": "manuscript.tex",
                        "document_sha256": _sha256_bytes(tex_bytes_deleted),
                        "embedded_locator": r"\label{fig:arch}",
                        "source_data": ["outputs/metrics.csv"],
                        "supports_claims": ["C1"],
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    tex_errs = validate_figures_file(
        tex_figs, evidence_root=tmp_path, claims_file=tex_claims, strict=True
    )
    assert any("embedded_locator" in err and "not found" in err for err in tex_errs)


def test_deleted_section_check_for_claim_manuscript_anchors(tmp_path: Path) -> None:
    (tmp_path / "paper").mkdir()
    ms_path = tmp_path / "paper" / "manuscript.md"
    ms_path.write_text(
        "# 1 Introduction\n\nEarlier work (see Section 4.2) is extended.\n\n"
        "## 4.2 Sensitivity Analysis\n\nResults hold across seeds.\n",
        encoding="utf-8",
    )
    claims_path = tmp_path / "claims.yml"
    claims_payload = {
        "claims": [
            {
                "id": "C1",
                "text": "Results hold across random seeds.",
                "evidence_type": "conceptual_mapping",
                "manuscript_anchors": ["Result section §4.2", "## Sensitivity Analysis"],
                "status": "supported",
            },
            {
                "id": "C2",
                "text": "Kizilkaya 2025 argues X in Section 9.",
                "evidence_type": "source_passage",
                "manuscript_anchors": [
                    "Abstract sentence 1 of Kizilkaya 2025",
                    "Section 9 of Smith et al. (2024)",
                ],
                "status": "supported",
            },
            {
                "id": "C3",
                "text": "Removed section claim",
                "manuscript_anchors": ["Section 8.1"],
                "status": "rejected",
            },
        ]
    }
    claims_path.write_text(yaml.safe_dump(claims_payload, sort_keys=False), encoding="utf-8")
    assert validate_claims_file(claims_path, evidence_root=tmp_path, strict=True) == []

    # Delete §4.2 heading even though Intro prose still mentions "Section 4.2"
    ms_path.write_text(
        "# 1 Introduction\n\nEarlier work (see Section 4.2) is extended.\n",
        encoding="utf-8",
    )
    errs = validate_claims_file(claims_path, evidence_root=tmp_path, strict=True)
    assert len(errs) == 2
    assert any("§4.2" in err and "not found" in err for err in errs)
    assert any("Sensitivity Analysis" in err and "not found" in err for err in errs)
    # External cited paper anchors and rejected claims must NOT trigger errors
    assert not any("C2" in err or "Section 9" in err for err in errs)
    assert not any("Section 8.1" in err for err in errs)


def test_figures_schema_run_ids_skill_doc_and_plugin_version() -> None:
    schema_src = REPO_ROOT / "skills" / "paper-memory-builder" / "references" / "figures.schema.json"
    schema_pkg = (
        REPO_ROOT
        / "src"
        / "research_hub"
        / "skills_data"
        / "paper-memory-builder"
        / "references"
        / "figures.schema.json"
    )
    assert schema_src.read_bytes() == schema_pkg.read_bytes()
    schema = json.loads(schema_src.read_text(encoding="utf-8"))
    assert "run_ids" in schema["$defs"]["display"]["properties"]
    validator = Draft202012Validator(schema)
    valid_doc = {"figures": [{"id": "Fig1", "file": "outputs/f1.png", "supports_claims": ["C1"], "run_ids": ["R1"]}]}
    invalid_doc = {"figures": [{"id": "Fig1", "file": "outputs/f1.png", "supports_claims": ["C1"], "run_ids": [""]}]}
    assert list(validator.iter_errors(valid_doc)) == []
    assert list(validator.iter_errors(invalid_doc))

    skill_src = (REPO_ROOT / "skills" / "paper-memory-builder" / "SKILL.md").read_text(encoding="utf-8")
    skill_pkg = (
        REPO_ROOT / "src" / "research_hub" / "skills_data" / "paper-memory-builder" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert skill_src == skill_pkg
    assert "single `.paper/` authority" in skill_src
    assert ".research/projects/<id>/.paper/" in skill_src

    plugin = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin["version"] == "0.5.54"


def test_context_audit_unified_paper_authority_and_coverage_disclosure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def _init_proj(ws: Path, pid: str) -> Path:
        pdir = ws / ".research" / "projects" / pid
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "project_manifest.yml").write_text(
            yaml.safe_dump(
                {
                    "project_name": pid,
                    "research_area": "ML",
                    "research_question": "RQ?",
                    "current_stage": "exploration",
                    "last_updated": "2026-12-01",
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        return pdir

    valid_claims = {
        "claims": [
            {
                "id": "C1",
                "text": "Baseline gap claim",
                "evidence_artifacts": [],
                "status": "gap",
                "gap_reason": "pending run",
            }
        ]
    }

    # 1. Both root .paper/ and project .paper/ exist -> WARN ambiguous authority
    ws_amb = tmp_path / "amb"
    p_amb = _init_proj(ws_amb, "p1")
    (ws_amb / ".paper").mkdir(parents=True)
    (p_amb / ".paper").mkdir(parents=True)
    (ws_amb / ".paper" / "claims.yml").write_text(yaml.safe_dump(valid_claims), encoding="utf-8")
    (p_amb / ".paper" / "claims.yml").write_text(yaml.safe_dump(valid_claims), encoding="utf-8")
    capsys.readouterr()
    rc_amb = context_audit(SimpleNamespace(vault=str(ws_amb), project_id="p1", strict=True), None)
    out_amb = capsys.readouterr().out
    assert rc_amb == 1
    assert "[WARN] ambiguous .paper/ authority: both .paper/ and .research/projects/p1/.paper/ exist" in out_amb

    # 2. Only root .paper/ exists with <= 1 project -> resolves to root with INFO disclosure
    ws_root = tmp_path / "single_root"
    p_root = _init_proj(ws_root, "p1")
    (ws_root / ".paper").mkdir(parents=True)
    (ws_root / ".paper" / "claims.yml").write_text(yaml.safe_dump(valid_claims), encoding="utf-8")
    capsys.readouterr()
    rc_root = context_audit(SimpleNamespace(vault=str(ws_root), project_id="p1", strict=True), None)
    out_root = capsys.readouterr().out
    assert rc_root == 0
    assert "[INFO] .paper/ authority resolved to workspace root (.paper/)" in out_root
    assert "[OK]   .paper/claims.yml validated" in out_root

    # 3. Multiple projects (>1) with only root .paper/ and unset scope -> skips root and discloses none present
    _init_proj(ws_root, "p2")
    capsys.readouterr()
    rc_multi = context_audit(SimpleNamespace(vault=str(ws_root), project_id="p1", strict=True), None)
    out_multi = capsys.readouterr().out
    assert rc_multi == 0
    assert "[INFO] .paper/ authority: none present (SQLite/workspace-only coverage)" in out_multi

    # 4. Explicit project.json paper_dir_scope="root" overrides >1 projects; "none" disables .paper/
    (p_root / "project.json").write_text(json.dumps({"paper_dir_scope": "root"}), encoding="utf-8")
    capsys.readouterr()
    rc_exp_root = context_audit(SimpleNamespace(vault=str(ws_root), project_id="p1", strict=True), None)
    out_exp_root = capsys.readouterr().out
    assert rc_exp_root == 0
    assert "[INFO] .paper/ authority resolved to workspace root (.paper/)" in out_exp_root
    assert "[OK]   .paper/claims.yml validated" in out_exp_root

    (p_root / "project.json").write_text(json.dumps({"paper_dir_scope": "none"}), encoding="utf-8")
    capsys.readouterr()
    rc_none = context_audit(SimpleNamespace(vault=str(ws_root), project_id="p1", strict=True), None)
    out_none = capsys.readouterr().out
    assert rc_none == 0
    assert "[INFO] .paper/ authority: none present (SQLite/workspace-only coverage)" in out_none


def test_release_authorization_candidate_binding_and_complete_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from research_hub.workflow_runtime import complete_workflow

    ws = tmp_path / "wf_ws"
    (ws / "drafts").mkdir(parents=True)
    manuscript = ws / "drafts" / "manuscript.md"
    manuscript.write_text("# Final Draft\n\nVerified claim.\n", encoding="utf-8")
    ms_sha = _sha256_bytes(manuscript.read_bytes())

    state_path = Path(initialize_workflow(ws, workflow_id="wf-rel")["state_path"])
    base_action = {
        "action_id": "rel-1",
        "tool": "release_packager",
        "mode": "write",
        "scope": ["drafts/manuscript.md"],
        "input_hashes": [],
        "parameters_hash": "0" * 64,
        "validation_contract": "release candidate verified",
    }

    # 1. Fails before current_stage == 'release'
    with pytest.raises(WorkflowContractError, match="current_stage == 'release'"):
        prepare_gated_action(state_path, base_action, gate="release_authorization")

    # Advance state to release with grounding evidence
    doc = load_state(state_path)
    doc["current_stage"] = "release"
    doc["artifacts"] = [
        {
            "path": "drafts/manuscript.md",
            "stage": "write",
            "sha256": ms_sha,
            "created_at": "2026-12-01T00:00:00Z",
        }
    ]
    _atomic_write_yaml(state_path, doc)

    # 2. Empty input_hashes or all-zero parameters_hash fails
    with pytest.raises(WorkflowContractError, match="verified candidate input_hashes and non-zero"):
        prepare_gated_action(state_path, base_action, gate="release_authorization")
    with pytest.raises(WorkflowContractError, match="verified candidate input_hashes and non-zero"):
        prepare_gated_action(
            state_path,
            {**base_action, "input_hashes": [ms_sha], "parameters_hash": "0" * 64},
            gate="release_authorization",
        )

    # 3. Symlink or escaping candidate_files rejected
    with pytest.raises(WorkflowContractError, match="safely inside workflow root"):
        prepare_gated_action(
            state_path,
            {**base_action, "candidate_files": ["../outside.md"]},
            gate="release_authorization",
        )

    # 4. Complete fails before release_authorization decision
    with pytest.raises(WorkflowContractError, match="accepted release_authorization"):
        complete_workflow(state_path)

    # 5. Prepare with candidate_files and --input-hash via CLI -> computes input_hashes + manifest digest + non-zero parameters_hash
    parser = build_parser()
    parsed = parser.parse_args(
        [
            "workflow",
            "prepare-action",
            "--state",
            str(state_path),
            "--action-id",
            "rel-1",
            "--gate",
            "release_authorization",
            "--tool",
            "release_packager",
            "--scope",
            "drafts/manuscript.md",
            "--input-hash",
            "a" * 64,
            "--candidate-file",
            "drafts/manuscript.md",
            "--json",
        ]
    )
    assert parsed.candidate_files == ["drafts/manuscript.md"]
    assert parsed.input_hashes == ["a" * 64]
    assert main(
        [
            "workflow",
            "prepare-action",
            "--state",
            str(state_path),
            "--action-id",
            "rel-1",
            "--gate",
            "release_authorization",
            "--tool",
            "release_packager",
            "--scope",
            "drafts/manuscript.md",
            "--input-hash",
            "a" * 64,
            "--candidate-file",
            "drafts/manuscript.md",
            "--json",
        ]
    ) == 0
    prep_out = json.loads(capsys.readouterr().out)
    pending = prep_out["state"]["pending_action"]
    assert "candidate_files" not in pending
    assert pending["input_hashes"] == ["a" * 64, ms_sha]
    manifest_sha = pending["resource_bounds"]["candidate_manifest_sha256"]
    assert len(manifest_sha) == 64 and manifest_sha != ("0" * 64)
    assert pending["parameters_hash"] == manifest_sha
    assert validate_workflow(state_path)["ok"] is True

    # 6. Cannot complete while still waiting_for_human
    with pytest.raises(WorkflowContractError, match="cannot complete workflow from status"):
        complete_workflow(state_path)

    # 7. Accept release_authorization, verify tampered pending_action fails, blocked while pending_external_action exists, then complete via CLI
    decide_workflow(
        state_path,
        outcome="accept",
        actor="human:lead",
        rationale="Candidate verified for release",
        action_hash=prep_out["action_hash"],
        _local_confirmation=_LOCAL_TTY_CONFIRMATION,
    )
    tampered_doc = load_state(state_path)
    tampered_doc["pending_action"]["scope"] = ["drafts/other.md"]
    _atomic_write_yaml(state_path, tampered_doc)
    with pytest.raises(WorkflowContractError, match="envelope hash mismatch"):
        complete_workflow(state_path)
    tampered_doc["pending_action"]["scope"] = ["drafts/manuscript.md"]
    _atomic_write_yaml(state_path, tampered_doc)
    ext = prepare_external_action(
        state_path, {"action_id": "ext-1", "tool": "zenodo", "mode": "write", "scope": ["drafts/manuscript.md"]}
    )
    with pytest.raises(WorkflowContractError, match="pending_external_action"):
        complete_workflow(state_path)

    # Clear pending_external_action via record_external_result and complete via CLI
    from research_hub.workflow_runtime import record_external_result

    record_external_result(state_path, action_hash=ext["action_hash"], result_ref="zenodo:123")
    capsys.readouterr()
    assert main(["workflow", "complete", "--state", str(state_path), "--json"]) == 0
    comp_out = json.loads(capsys.readouterr().out)
    assert comp_out["ok"] is True
    assert comp_out["current_stage"] == "release"
    assert comp_out["status"] == "completed"
    assert comp_out["state"]["pending_action"] is None
    assert comp_out["state"]["pending_external_action"] is None
    assert validate_workflow(state_path)["ok"] is True

    # Idempotent re-complete
    assert complete_workflow(state_path)["status"] == "completed"


def test_release_authorization_blocks_candidate_tampering_at_decide_and_complete(tmp_path: Path) -> None:
    from research_hub.workflow_runtime import complete_workflow

    ws = tmp_path / "tamper_ws"
    (ws / "drafts").mkdir(parents=True)
    baseline = ws / "drafts" / "baseline.md"
    baseline.write_text("# Baseline\n", encoding="utf-8")
    manuscript = ws / "drafts" / "release_candidate.md"
    manuscript.write_text("# Original Draft\n\nVerified claim.\n", encoding="utf-8")

    state_path = Path(initialize_workflow(ws, workflow_id="wf-tamper")["state_path"])
    doc = load_state(state_path)
    doc["current_stage"] = "release"
    doc["artifacts"] = [
        {
            "path": "drafts/baseline.md",
            "stage": "write",
            "sha256": _sha256_bytes(baseline.read_bytes()),
            "created_at": "2026-12-01T00:00:00Z",
        }
    ]
    _atomic_write_yaml(state_path, doc)

    prep_decide = prepare_gated_action(
        state_path,
        {
            "action_id": "rel-tamper-1",
            "tool": "release_packager",
            "mode": "write",
            "scope": ["drafts/release_candidate.md"],
            "input_hashes": ["b" * 64],
            "parameters_hash": "0" * 64,
            "validation_contract": "release candidate verified",
            "candidate_files": ["drafts/release_candidate.md"],
        },
        gate="release_authorization",
    )
    assert "candidate_manifest_json" in prep_decide["state"]["pending_action"]["resource_bounds"]

    # Mutate candidate file between prepare and accept -> accept must reject
    manuscript.write_text("# Tampered Draft\n\nSilent edit.\n", encoding="utf-8")
    with pytest.raises(WorkflowContractError, match="changed on disk since preparation"):
        decide_workflow(
            state_path,
            outcome="accept",
            actor="human:lead",
            rationale="Attempt accept on modified file",
            action_hash=prep_decide["action_hash"],
            _local_confirmation=_LOCAL_TTY_CONFIRMATION,
        )

    # Fresh workflow state -> prepare -> accept -> mutate on disk before complete -> complete must reject
    ws2 = tmp_path / "tamper_ws2"
    (ws2 / "drafts").mkdir(parents=True)
    baseline2 = ws2 / "drafts" / "baseline.md"
    baseline2.write_text("# Baseline 2\n", encoding="utf-8")
    manuscript2 = ws2 / "drafts" / "release_candidate.md"
    manuscript2.write_text("# Clean Draft\n\nVerified claim.\n", encoding="utf-8")
    state_path2 = Path(initialize_workflow(ws2, workflow_id="wf-tamper-2")["state_path"])
    doc2 = load_state(state_path2)
    doc2["current_stage"] = "release"
    doc2["artifacts"] = [
        {
            "path": "drafts/baseline.md",
            "stage": "write",
            "sha256": _sha256_bytes(baseline2.read_bytes()),
            "created_at": "2026-12-01T00:00:00Z",
        }
    ]
    _atomic_write_yaml(state_path2, doc2)

    prep_comp = prepare_gated_action(
        state_path2,
        {
            "action_id": "rel-tamper-2",
            "tool": "release_packager",
            "mode": "write",
            "scope": ["drafts/release_candidate.md"],
            "input_hashes": ["c" * 64],
            "parameters_hash": "0" * 64,
            "validation_contract": "release candidate verified",
            "candidate_files": ["drafts/release_candidate.md"],
        },
        gate="release_authorization",
    )
    decide_workflow(
        state_path2,
        outcome="accept",
        actor="human:lead",
        rationale="Accepted before post-decision tampering",
        action_hash=prep_comp["action_hash"],
        _local_confirmation=_LOCAL_TTY_CONFIRMATION,
    )
    manuscript2.write_text("# Post-Decision Tamper\n\nBypass attempt.\n", encoding="utf-8")
    with pytest.raises(WorkflowContractError, match="changed on disk since preparation"):
        complete_workflow(state_path2)


def test_paper_memory_latex_label_not_masked_by_ref_and_sequential_sections() -> None:
    from research_hub.paper_memory import _locator_present_in_document

    latex_doc = (
        "% \\section{Commented Out}\n"
        "\\section{Introduction}\n"
        "See Section~\\ref{sec:deleted} and \\section*{Acknowledgments}.\n"
        "\\section{Methods}\\label{sec:methods}\n"
        "\\subsection{Study Area}\n"
        "\\subsubsection{Gauges}\n"
    )
    # \\ref{sec:deleted} without \\label{sec:deleted} must NOT be treated as present
    assert _locator_present_in_document("\\label{sec:methods}", latex_doc) is True
    assert _locator_present_in_document("\\label{sec:deleted}", latex_doc) is False

    # Sequential LaTeX section numbering ignores % comments and \\section*
    assert _locator_present_in_document("Section 1", latex_doc) is True
    assert _locator_present_in_document("Section 2", latex_doc) is True
    assert _locator_present_in_document("Section 2.1", latex_doc) is True
    assert _locator_present_in_document("Section 2.1.1", latex_doc) is True
    assert _locator_present_in_document("Section 3", latex_doc) is False
