"""The first review should surface decisions without echoing the manuscript."""
import json

from research_hub import mcp_server
from research_hub.citation_verifier import cli_verify_citations
from tests._mcp_helpers import _get_mcp_tool


def _tool():
    return _get_mcp_tool(mcp_server.mcp, "verify_manuscript_citations").fn


def _fixture(tmp_path):
    ms = tmp_path / "private-study.md"
    ms.write_text(
        "# Unpublished heading\n\n" + "\n\n".join(
            f"Confidential finding {i} (Smith, 2023)." for i in range(10)
        ) + "\n\nMissing (Doe, 2020).\n\n# References\n\n"
        "[1] Smith, J. (2023). Private study. Hydrology. 10.1000/study\n",
        encoding="utf-8",
    )
    packet = {"assessments": [
        {"occurrence_id": f"occ-{i}", "verdict": "supported", "evidence_quote": "Private quote"}
        for i in range(1, 9)
    ] + [{"occurrence_id": "occ-9", "verdict": "supported"},
         {"occurrence_id": "occ-10", "verdict": "contradicted"}]}
    return dict(project_root=str(tmp_path), manuscript=ms.name, enrichment=packet,
                zotero_mode="off", obsidian_mode="off")


def test_compact_mcp_prioritizes_late_contradiction_and_keeps_details_local(tmp_path):
    opts = _fixture(tmp_path)
    full = _tool()(**opts)
    assert full["ok"] and "Confidential" in full["occurrences"][0]["sentence"]
    compact = _tool()(**opts, view="summary")
    assert compact["ok"] and compact["summary"]["total_occurrences"] == 11
    assert compact["summary"]["supported"] == 1
    assert compact["summary"]["quote_matches"] == 0
    assert compact["summary"]["quote_warnings"] == compact["warning_count"] == 8
    assert compact["summary"]["cited_not_in_references"] == 1
    assert compact["next_action"].startswith("Review the contradictory")
    assert compact["first_occurrence"] == "occ-10"
    assert compact["backends"] == {"zotero": False, "obsidian": False}
    for hidden in ["Confidential", "Unpublished", "private-study", "Private", str(tmp_path)]:
        assert hidden not in json.dumps(compact)
    assert len(json.dumps(compact)) < 1200
    assert not (tmp_path / ".paper").exists()


def test_human_output_leads_with_action_and_bounds_warning_repetition(tmp_path, capsys):
    opts = _fixture(tmp_path)
    packet = tmp_path / "packet.json"
    packet.write_text(json.dumps(opts["enrichment"]), encoding="utf-8")
    assert cli_verify_citations([
        "--project", str(tmp_path), "--manuscript", opts["manuscript"],
        "--enrich-from", str(packet), "--zotero", "off", "--obsidian", "off",
    ]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "occ-10" in lines[0] and "contradict" in lines[0]
    assert len(lines) <= 6
    assert "8 warnings" in " ".join(lines)
    assert "--json" in " ".join(lines)


def test_empty_scan_and_error_cannot_look_like_a_pass(tmp_path):
    options = dict(project_root=str(tmp_path), manuscript="private-study.md",
                   obsidian_mode="off", zotero_mode="off", view="summary")
    missing = _tool()(**options)
    assert not missing["ok"] and "error" in missing
    assert "private-study" not in json.dumps(missing)
    assert str(tmp_path) not in json.dumps(missing)
    (tmp_path / "private-study.md").write_text("An uncited paragraph.", encoding="utf-8")
    empty = _tool()(**options)
    assert empty["summary"]["total_occurrences"] == 0
    assert "No citations detected" in empty["next_action"]
    assert empty["first_occurrence"] is None


def test_first_scan_uses_the_local_summary_in_both_install_paths():
    from pathlib import Path

    project = Path(__file__).resolve().parents[1]
    for base in ("skills", "src/research_hub/skills_data"):
        skill = project / base / "paper-memory-builder"
        reference = (skill / "references/citation-verification-and-sync.md").read_text(encoding="utf-8")
        first = reference.split("### Step 1", 1)[1].split("### Step 2", 1)[0]
        snippet = first.split("```bash", 1)[1].split("```", 1)[0]
        assert "--zotero off --obsidian off" in snippet
        assert "--json" not in snippet and "--write-local" not in snippet
        assert 'view="summary"' in first
        assert 'zotero_mode="off"' in first and 'obsidian_mode="off"' in first


def test_inputs_only_limits_reads_without_dropping_explicit_bibliography(tmp_path, monkeypatch):
    from research_hub import citation_verifier as cv

    (tmp_path / "raw").mkdir()
    ms = tmp_path / "paper.tex"
    ms.write_text(r"Example \cite{smith}.\bibliography{other}", encoding="utf-8")
    other = tmp_path / "other.bib"
    other.write_text("@article{other,title={Different article},year={2020}}", encoding="utf-8")
    selected = tmp_path / "selected.bib"
    selected.write_text("@article{smith,title={Selected article},year={2021}}", encoding="utf-8")

    def unexpected_scan(*args, **kwargs):
        raise AssertionError("Unexpected ambient source scan")

    monkeypatch.setattr(cv, "_scan_workspace_sources", unexpected_scan)
    monkeypatch.setattr(cv, "_scan_obsidian_notes", unexpected_scan)
    parse_bib = cv._parse_bib_file

    def selected_only(path):
        assert path == selected
        return parse_bib(path)

    monkeypatch.setattr(cv, "_parse_bib_file", selected_only)
    args = dict(project_root=str(tmp_path), manuscript=ms.name, inputs_only=True)
    scan = _tool()(**args)
    assert scan["ok"] and scan["references"] == []
    assert not scan["backends"]["zotero"]["available"]
    assert not scan["backends"]["obsidian"]["available"]
    scan = _tool()(**args, bib=str(selected))
    assert scan["ok"] and scan["references"][0]["cite_key"] == "smith"
    assert not _tool()(project_root=str(tmp_path), inputs_only=True)["ok"]
    for conflict in ({"verify_online": True}, {"zotero_mode": "require"}, {"obsidian_mode": "require"}):
        assert not _tool()(**args, **conflict)["ok"]


def test_inputs_only_cli_does_not_pick_up_a_sibling_bib(tmp_path, capsys):
    (tmp_path / "draft.md").write_text("Text [@other].", encoding="utf-8")
    (tmp_path / "other.bib").write_text("@article{other,title={Different article},year={2020}}", encoding="utf-8")
    assert cli_verify_citations(["--project", str(tmp_path), "--manuscript", "draft.md",
                                 "--inputs-only", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["summary"]["total_references"] == 0
    assert result["summary"]["cited_not_in_references"] == 1


def test_project_relative_companions_resolve_beside_project_not_server(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    (project / "draft.md").write_text("First [@chen].", encoding="utf-8")
    (project / "chosen.bib").write_text("@article{chen,title={Canopy},year={2022}}", encoding="utf-8")
    packet = {"assessments": [{"occurrence_id": "occ-1", "verdict": "contradicted"}]}
    (project / "review.json").write_text(json.dumps(packet), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "chosen.bib").write_text("@article{other,title={Different},year={2023}}", encoding="utf-8")
    (tmp_path / "review.json").write_text("{}", encoding="utf-8")

    opts = dict(project_root=str(project), manuscript="draft.md", inputs_only=True, view="summary")
    expected = _tool()(**opts, bib=str(project / "chosen.bib"), enrichment=packet)
    assert expected["ok"] and expected["summary"]["contradicted"] == 1
    assert _tool()(**opts, bib="chosen.bib", enrichment=packet) == expected
    assert _tool()(**opts, bib=str(project / "chosen.bib"), enrichment="review.json") == expected
    assert _tool()(**opts, bib="chosen.bib", enrichment="review.json") == expected


def test_summary_identifies_input_to_repair_without_echoing_paths(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    (project / "draft.md").write_text("First [@chen].", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "other.bib").write_text("@article{chen,title={Canopy},year={2022}}", encoding="utf-8")
    for field, value, name in [
        ("manuscript", "missing.md", "manuscript"),
        ("bib", "other.bib", "bibliography"),
        ("enrichment", "missing.json", "enrichment"),
    ]:
        result = _tool()(project_root=str(project), inputs_only=True, view="summary",
                         **{"manuscript": "draft.md", field: value})
        assert not result["ok"] and name in result["error"].lower()
        assert str(tmp_path) not in json.dumps(result)
        assert value not in json.dumps(result)
