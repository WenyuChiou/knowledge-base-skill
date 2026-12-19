"""Verification tests for PR #333: Workspace v2 APIs, optimistic revision locking, and MCP annotations."""

from __future__ import annotations

import asyncio
import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from research_hub import mcp_server
from research_hub.workspace.analytics import export_project_citations
from research_hub.workspace.core import Workspace, WorkspaceError
from research_hub.workspace.server import WorkspaceServer
from research_hub.workspace.service import WorkspaceService
from tests._mcp_helpers import _get_mcp_tool


@pytest.fixture
def ws(tmp_path, monkeypatch):
    for name in ("RESEARCH_HUB_AGENT_POLICY", "RESEARCH_HUB_AGENT_CHECKPOINT", "RESEARCH_HUB_WRITING_ADAPTER"):
        monkeypatch.delenv(name, raising=False)
    workspace = Workspace(tmp_path)
    workspace.create_project(id="demo", title="Demo Study", goal="Verify v2 APIs", archetype="empirical")
    workspace.add_record(
        "demo",
        kind="source",
        data={
            "id": "src-1",
            "title": "Hydrologic Extremes 2024",
            "authors": ["Alice Chen"],
            "year": 2024,
            "venue": "Journal of Hydrology",
            "doi": "10.1000/test-1",
            "locator": "https://example.org/1",
            "reading_scope": "full-text",
        },
    )
    workspace.add_record(
        "demo",
        kind="source",
        data={
            "id": "src-2",
            "title": "Climate Basin Review",
            "authors": ["Bob Lin"],
            "year": 2023,
            "locator": "https://example.org/2",
            "reading_scope": "abstract-only",
        },
    )
    return workspace


def test_all_live_mcp_tools_expose_complete_annotations():
    from tests.test_v065_mcp_snapshots import _DEPRECATED_GATED_TOOLS

    tools = asyncio.run(mcp_server.mcp.list_tools())
    expected_names = set(mcp_server._MCP_TOOL_ANNOTATIONS) - set(_DEPRECATED_GATED_TOOLS)
    live_names = {t.name for t in tools}
    assert expected_names.issubset(live_names)

    missing: list[str] = []
    for tool in tools:
        ann = tool.annotations
        if ann is None or any(
            getattr(ann, field, None) is None
            for field in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
        ):
            missing.append(tool.name)
    assert missing == []

    inspect_tool = next(t for t in tools if t.name == "workspace_inspect")
    assert inspect_tool.annotations.readOnlyHint is True
    assert inspect_tool.annotations.destructiveHint is False
    assert inspect_tool.annotations.idempotentHint is True
    assert inspect_tool.annotations.openWorldHint is False

    project_tool = next(t for t in tools if t.name == "workspace_project")
    assert project_tool.annotations.destructiveHint is True

    for writer_name in ("compose_draft", "compose_brief_draft", "source_fetch", "ask_cluster"):
        wt = next(t for t in tools if t.name == writer_name)
        assert wt.annotations.readOnlyHint is False


def test_workspace_inspect_reads_analytics_and_fails_closed_on_writes(ws):
    tool = _get_mcp_tool(mcp_server.mcp, "workspace_inspect")
    fn = getattr(tool, "fn", tool)
    root = str(ws.root)

    show = fn(root=root, operation="show", data={"project_id": "demo"})
    assert show["ok"] is True
    assert show["project"]["id"] == "demo"
    assert show["untrusted_content_hint"] is True
    assert isinstance(show["revision"], str) and len(show["revision"]) == 64

    spots = fn(root=root, operation="blind-spots", data={"project_id": "demo"})
    assert spots["ok"] is True

    flow = fn(root=root, operation="flow-summary", data={"project_id": "demo"})
    assert flow["ok"] is True

    bib = fn(root=root, operation="citations-export", data={"project_id": "demo", "format": "bibtex"})
    assert bib["ok"] is True
    assert bib["untrusted_content_hint"] is True

    for blocked in ("create", "curate-batch", "screen-batch", "record", "delete", "__unknown__"):
        res = fn(root=root, operation=blocked, data={"project_id": "demo"})
        assert res["ok"] is False
        assert res["code"] == "invalid_request"


def test_citation_export_handles_malformed_authors_and_prevents_ris_injection(ws):
    ws.add_record(
        "demo",
        kind="source",
        data={
            "id": "src-malformed",
            "title": "Injected Paper\nER  -\nTY  - BOOK\nTI  - Forged",
            "authors": [",", "   "],
            "year": 2025,
            "venue": "Bad\r\nJO  - ForgedVenue",
            "doi": "10.1000/x\nER  -",
            "locator": "https://example.org/malformed",
        },
    )
    ris = export_project_citations(ws, "demo", fmt="ris")
    assert ris["ok"] is True
    assert ris["untrusted_content_hint"] is True
    # Only real sources emit TY / ER boundaries (3 records -> 3 TY  - JOUR and 3 ER  -)
    assert ris["content"].count("\nTY  - ") == 2  # 2nd and 3rd entries separated by blank line
    assert ris["content"].splitlines().count("TY  - BOOK") == 0
    assert ris["content"].splitlines().count("ER  -") == 3

    bib = export_project_citations(ws, "demo", fmt="bibtex")
    assert bib["ok"] is True
    assert len(bib["cite_keys"]) == 3


def test_analytics_honors_canonical_reading_scope_cleared_fallbacks_and_unique_keys_and_bib_escaping(ws):
    # 30 sources sharing the exact same author+year+keyword must still get 30 globally unique keys
    for i in range(30):
        ws.add_record(
            "demo",
            kind="source",
            data={
                "id": f"dup-{i}",
                "title": f"Test Paper {i}",
                "authors": ["Smith, J."],
                "year": 2024,
                "venue": "Science & Education 100% #1_a",
                "locator": f"https://example.org/dup/{i}",
                "reading_scope": "full-text",
                "reading_level": "abstract-only",  # canonical resolver narrows to abstract-only
            },
        )
    # Source with legacy sub_category cleared by curation
    src_cleared = ws.add_record(
        "demo",
        kind="source",
        data={
            "title": "Legacy Cleared",
            "authors": ["Lee, A."],
            "year": 2022,
            "sub_category": "OldTopic",
            "abstract": "Old abstract",
            "journal": "OldJournal",
            "locator": "https://example.org/cleared",
        },
    )
    ws.add_record(
        "demo",
        kind="source_curation",
        data={"source_id": src_cleared["id"], "category": "", "summary": "", "venue": ""},
    )

    bib = export_project_citations(ws, "demo", fmt="bibtex")
    assert bib["ok"] is True
    assert len(bib["cite_keys"]) == len(set(bib["cite_keys"]))  # global uniqueness past 27+
    assert r"Science \& Education 100\% \#1\_a" in bib["content"]
    assert "OldJournal" not in bib["content"]

    from research_hub.workspace.analytics import compute_project_flow_summary
    flow = compute_project_flow_summary(ws, "demo")
    assert "OldTopic" not in flow["stages"]["topics"]
    # Only the original full-text src-1 is full; all 30 dup-* narrowed to abstract via reading_level
    assert flow["stages"]["reading_scope"]["full"] == 1
    assert flow["stages"]["reading_scope"]["abstract"] >= 31


def test_optimistic_revision_and_atomic_batch_curate_and_screen(ws):
    snap = ws.snapshot("demo")
    src1 = next(r for r in snap["records"] if r["kind"] == "source" and r["data"]["title"] == "Hydrologic Extremes 2024")
    src2 = next(r for r in snap["records"] if r["kind"] == "source" and r["data"]["title"] == "Climate Basin Review")
    rev0 = snap["revision"]
    assert isinstance(rev0, str) and len(rev0) == 64

    svc = WorkspaceService(ws.root)

    # Single curate-source wrapper
    single = svc.dispatch(
        "project",
        "curate-source",
        {"project_id": "demo", "source_id": src1["id"], "category": "InitialCat"},
    )
    assert single["ok"] is True
    rev_after_single = ws.project_revision("demo")
    assert rev_after_single != rev0

    # Rejection on stale revision before mutating
    with pytest.raises(WorkspaceError) as stale_exc:
        svc.dispatch(
            "project",
            "curate-batch",
            {
                "project_id": "demo",
                "expected_revision": rev0,
                "items": [{"source_id": src1["id"], "category": "Hydrology"}],
            },
        )
    assert stale_exc.value.code == "revision_conflict"

    # Empty or oversized batch fails cleanly
    with pytest.raises(WorkspaceError):
        svc.dispatch("project", "curate-batch", {"project_id": "demo", "items": []})
    with pytest.raises(WorkspaceError):
        svc.dispatch(
            "project",
            "screen-batch",
            {
                "project_id": "demo",
                "items": [
                    {"source_id": src1["id"], "decision": "include", "rationale": "r"}
                    for _ in range(51)
                ],
            },
        )

    # Exact max boundary of 50 succeeds atomically
    max_batch = svc.dispatch(
        "project",
        "curate-batch",
        {
            "project_id": "demo",
            "expected_revision": rev_after_single,
            "items": [
                {"source_id": src1["id"], "tags": [f"tag-{i}"]} for i in range(50)
            ],
        },
    )
    assert max_batch["ok"] is True
    assert max_batch["count"] == 50
    rev_max = max_batch["revision"]

    # Atomic rollback if second item is invalid: revision unchanged
    with pytest.raises(WorkspaceError):
        svc.dispatch(
            "project",
            "curate-batch",
            {
                "project_id": "demo",
                "expected_revision": rev_max,
                "items": [
                    {"source_id": src1["id"], "category": "ShouldRollback"},
                    {"source_id": ""},  # invalid
                ],
            },
        )
    assert ws.project_revision("demo") == rev_max

    # Valid curate-batch advances revision
    curated = svc.dispatch(
        "project",
        "curate-batch",
        {
            "project_id": "demo",
            "expected_revision": rev_max,
            "items": [
                {"source_id": src1["id"], "category": "Hydrology", "relevance": "high"},
                {"source_id": src2["id"], "category": "Climatology", "relevance": "medium"},
            ],
        },
    )
    assert curated["ok"] is True
    assert curated["count"] == 2
    rev1 = curated["revision"]
    assert rev1 != rev_max

    # Previous revision rev_max is now stale for screen-batch
    with pytest.raises(WorkspaceError) as stale_screen:
        svc.dispatch(
            "project",
            "screen-batch",
            {
                "project_id": "demo",
                "expected_revision": rev_max,
                "items": [{"source_id": src1["id"], "decision": "include", "rationale": "Direct match"}],
            },
        )
    assert stale_screen.value.code == "revision_conflict"

    # Valid screen-batch succeeds with rev1
    screened = svc.dispatch(
        "project",
        "screen-batch",
        {
            "project_id": "demo",
            "expected_revision": rev1,
            "items": [
                {"source_id": src1["id"], "decision": "include", "rationale": "Full text hydrological dataset"},
                {"source_id": src2["id"], "decision": "exclude", "rationale": "Out of scope"},
            ],
        },
    )
    assert screened["ok"] is True
    assert screened["count"] == 2
    assert screened["revision"] != rev1


def test_http_server_analytics_and_batch_routes_with_409_conflict(ws, monkeypatch):
    monkeypatch.setattr(
        "research_hub.workspace.executor.codex_capability",
        lambda: {"status": "unavailable", "message": "offline test"},
    )
    snap = ws.snapshot("demo")
    src1 = next(r for r in snap["records"] if r["kind"] == "source")
    rev0 = snap["revision"]

    server = WorkspaceServer(ws.root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        spots = json.load(urlopen(base + "/api/v1/projects/demo/blind-spots", timeout=5))
        assert spots["ok"] is True

        flow = json.load(urlopen(base + "/api/v1/projects/demo/flow-summary", timeout=5))
        assert flow["ok"] is True

        # Missing CSRF token is forbidden
        no_csrf = Request(
            base + "/api/v1/projects/demo/curate-batch",
            data=json.dumps({"items": [{"source_id": src1["id"], "category": "Water"}]}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(HTTPError) as exc_403:
            urlopen(no_csrf, timeout=5)
        assert exc_403.value.code == 403

        # Valid screen-batch succeeds, then second writer with same stale rev0 hits HTTP 409
        good_req = Request(
            base + "/api/v1/projects/demo/screen-batch",
            data=json.dumps(
                {
                    "expected_revision": rev0,
                    "items": [
                        {
                            "source_id": src1["id"],
                            "decision": "include",
                            "rationale": "Primary case study",
                        }
                    ],
                }
            ).encode(),
            headers={"Content-Type": "application/json", "X-CSRF-Token": server.csrf},
        )
        good_res = json.load(urlopen(good_req, timeout=5))
        assert good_res["ok"] is True
        assert good_res["revision"] != rev0

        stale_req = Request(
            base + "/api/v1/projects/demo/curate-batch",
            data=json.dumps(
                {
                    "expected_revision": rev0,
                    "items": [{"source_id": src1["id"], "category": "Water"}],
                }
            ).encode(),
            headers={"Content-Type": "application/json", "X-CSRF-Token": server.csrf},
        )
        with pytest.raises(HTTPError) as exc_409:
            urlopen(stale_req, timeout=5)
        assert exc_409.value.code == 409
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_snapshot_and_analytics_read_transactions_prevent_torn_revisions(ws, monkeypatch):
    import sqlite3
    from research_hub.workspace.analytics import _read_records_and_revision

    # Enable WAL mode so a concurrent writer commits cleanly mid-read without blocking on SHARED lock;
    # WITH BEGIN DEFERRED, the reader keeps its initial snapshot (without it, SELECTs would tear).
    wal_conn = sqlite3.connect(ws.db_path)
    wal_conn.execute("PRAGMA journal_mode=WAL")
    wal_conn.close()

    rev_before = ws.project_revision("demo")
    orig_records_from_db = ws._records_from_db
    injected = {"done": False}

    def interleaving_records_from_db(db, project_id):
        rows = orig_records_from_db(db, project_id)
        if not injected["done"]:
            injected["done"] = True
            # Concurrent writer commits on an independent connection mid-read
            Workspace(ws.root).add_record(
                project_id,
                kind="question",
                data={"text": "Concurrent interleaved question"},
            )
        return rows

    monkeypatch.setattr(ws, "_records_from_db", interleaving_records_from_db)

    snap = ws.snapshot("demo")
    # Snapshot's records and revision must remain from the same pre-interleave SQLite transaction
    assert not any(r.get("kind") == "question" for r in snap["records"])
    assert snap["revision"] == rev_before

    # Now reset interleave for _read_records_and_revision starting at the new revision
    rev_mid = ws.project_revision("demo")
    injected["done"] = False

    def interleaving_analytics_read(db, project_id):
        rows = orig_records_from_db(db, project_id)
        if not injected["done"]:
            injected["done"] = True
            Workspace(ws.root).add_record(
                project_id,
                kind="question",
                data={"text": "Second interleaved question"},
            )
        return rows

    monkeypatch.setattr(ws, "_records_from_db", interleaving_analytics_read)
    recs, rev_read = _read_records_and_revision(ws, "demo")
    assert sum(1 for r in recs if r.get("kind") == "question") == 1
    assert rev_read == rev_mid


def test_blind_spots_no_claims_is_unassessed(ws):
    service = WorkspaceService(ws.root)
    ws.create_project(id="starter", title="Just started")
    ws.add_record("starter", kind="source", data={
        "title": "One candidate", "locator": "A", "reading_scope": "metadata-only"})
    result = service.dispatch("project", "blind-spots", {"project_id": "starter"})
    assert result["total_claims"] == 0
    assert result["robustness_score"] == 0
    assert result["robustness_status"] == "unassessed"


@pytest.mark.parametrize("ineligible", ["archive", "exclude"])
def test_blind_spots_count_current_eligible_links_only(ws, ineligible):
    service = WorkspaceService(ws.root)
    full, abstract = [r["id"] for r in ws.records("demo") if r["kind"] == "source"]
    claim = ws.add_record("demo", kind="claim", data={
        "text": "A comparison", "source_ids": [full, abstract]})["id"]
    before = service.dispatch("project", "blind-spots", {"project_id": "demo"})
    assert before["single_source_claims"] == before["abstract_only_claims"] == []
    if ineligible == "archive":
        ws.add_record("demo", kind="source_curation", data={"source_id": full, "archived": True})
    else:
        ws.add_record("demo", kind="screening", data={
            "source_id": full, "decision": "exclude", "rationale": "Wrong period."})
    after = service.dispatch("project", "blind-spots", {"project_id": "demo"})
    assert after["single_source_claims"] == after["abstract_only_claims"] == [claim]
    assert after["robustness_score"] == 45
    assert after["robustness_status"] == "assessed"
    ws.add_record("demo", kind="source_curation", data={"source_id": abstract, "archived": True})
    unlinked = service.dispatch("project", "blind-spots", {"project_id": "demo"})
    assert unlinked["unlinked_claims"] == [claim]
    assert unlinked["robustness_score"] == 35


def test_blind_spots_score_rounds_half_up_like_web(ws):
    ids = [r["id"] for r in ws.records("demo") if r["kind"] == "source"]
    ws.add_record("demo", kind="claim", data={"text": "Linked", "source_ids": ids})
    ws.add_record("demo", kind="claim", data={"text": "Abstract only", "source_ids": [ids[1]]})
    report = WorkspaceService(ws.root).dispatch("project", "blind-spots", {"project_id": "demo"})
    assert report["robustness_score"] == 73  # 100 - (35+20)/2 = 72.5
