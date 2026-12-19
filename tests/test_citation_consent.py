"""Exercise the registered MCP sync tool in an isolated, offline vault."""
import pytest

from research_hub import mcp_server
from tests._mcp_helpers import _get_mcp_tool


@pytest.fixture
def sync(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "paper.md").write_text("# Introduction\nResearch in progress.", encoding="utf-8")
    tool = _get_mcp_tool(mcp_server.mcp, "sync_manuscript_citations").fn

    def run(ids=("new-a", "new-b"), **flags):
        packet = {"candidate_additions": [
            {"candidate_id": cid, "title": f"Sample paper {i}", "doi": f"10.1000/test-{i}",
             "approved": True, "target_section": "Methods", "cited_aspect": "Pilot"}
            for i, cid in enumerate(ids)
        ]}
        return tool(project_root=str(tmp_path), manuscript="paper.md",
                    zotero_mode="off", obsidian_mode="require",
                    offline_trust_identifiers=True, enrichment=packet, **flags)
    return run


@pytest.mark.parametrize("flags", [{}, {"dry_run": False}, {"apply": True, "dry_run": True}])
def test_explicit_apply_is_required_and_preview_wins(tmp_path, sync, flags):
    result = sync(**flags)
    assert result["ok"] and result["dry_run"]
    assert not (tmp_path / "manuscripts").exists()
    assert not list((tmp_path / "raw").rglob("*.md"))
    assert result["summary"]["items_considered"] == 0
    assert [item["candidate_id"] for item in result["candidate_additions"]] == ["new-a", "new-b"]
    assert not any(item["approved"] for item in result["candidate_additions"])


@pytest.mark.parametrize(("ids", "expected"), [(None, 0), ("new-a", 1), (["new-b"], 1), ("all", 2)])
def test_only_explicit_selection_changes_the_library(tmp_path, sync, ids, expected):
    result = sync(apply=True, approve_candidates=ids)
    assert result["ok"] and not result["dry_run"]
    assert result["summary"]["items_considered"] == expected
    notes = list((tmp_path / "raw").rglob("*.md"))
    assert len(notes) == expected
    if expected == 1:
        chosen = 0 if ids == "new-a" else 1
        assert f"10.1000/test-{chosen}" in notes[0].read_text(encoding="utf-8")


@pytest.mark.parametrize(("ids", "chosen"), [
    (("new-a", "new-a"), "new-a"), (("new-a",), "stale"), (("all", "new-b"), "all"),
])
def test_unclear_selection_stops_before_write(tmp_path, sync, ids, chosen):
    result = sync(ids, approve_candidates=chosen, apply=True)
    assert not result["ok"] and "candidate" in result["error"].lower()
    assert not (tmp_path / "manuscripts").exists()
    assert not list((tmp_path / "raw").rglob("*.md"))
