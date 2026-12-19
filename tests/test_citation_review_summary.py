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
