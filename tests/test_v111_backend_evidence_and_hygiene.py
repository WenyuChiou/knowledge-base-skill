"""Regression tests for PR A (v1.11.0 Backend Evidence Integrity, Hygiene, Speed & MCP Contract)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

import pytest

import research_hub.cli as legacy_cli_mod
import research_hub.cli_entry as cli_entry_mod
import research_hub.notebooklm.auth as nlm_auth_mod
import research_hub.notebooklm.client as nlm_client_mod
import research_hub.search.crossref as crossref_mod
import research_hub.search.openalex as openalex_mod
import research_hub.workspace.bootstrap as bootstrap_mod
import research_hub.workspace.core as core_mod
import research_hub.workspace.hygiene as hygiene_mod
import research_hub.workspace.integrations as integrations_mod
import research_hub.workspace.sync_hooks as sync_hooks_mod
from research_hub.search.base import SearchResult
from research_hub.workspace.actions import ActionService
from research_hub.workspace.analytics import compute_project_flow_summary, export_project_citations
from research_hub.workspace.bootstrap import bootstrap_project_topic
from research_hub.workspace.core import Workspace, WorkspaceError, digest, encoded, file_hash
from research_hub.workspace.hygiene import apply_workspace_hygiene, inspect_workspace_hygiene
from research_hub.workspace.server import WorkspaceServer
from research_hub.workspace.service import WorkspaceService
from research_hub.workspace.tasks import TaskService, _LOCAL_HUMAN


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    for var in (
        "ZOTERO_API_KEY",
        "ZOTERO_LIBRARY_ID",
        "ZOTERO_LIBRARY_TYPE",
        "RESEARCH_HUB_CONFIG",
        "RESEARCH_HUB_WORKSPACE_ROOT",
    ):
        monkeypatch.delenv(var, raising=False)
    for proxy_var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(proxy_var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


def _fetch_csrf(base: str) -> str:
    import re

    with urlopen(f"{base}/app/", timeout=5) as resp:
        html = resp.read().decode("utf-8")
    match = re.search(r'<meta name="research-hub-csrf-token" content="([^"]+)"', html)
    assert match
    return match.group(1)


def _get_json(url: str) -> tuple[int, dict]:
    try:
        with urlopen(url, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_json(url: str, payload: dict, *, csrf: str | None = None, origin: str | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if csrf is not None:
        headers["X-CSRF-Token"] = csrf
    if origin is not None:
        headers["Origin"] = origin
    req = Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# 1. E02: _project_revision_from_db includes upstream_sha256 & note;
#    relink_dependency returns noop_reason & remaining_stale_reasons
# ---------------------------------------------------------------------------


def test_e02_hash_only_relink_bumps_revision_and_noop_reasons(tmp_path: Path):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-e02", title="E02 Revision & Relink")

    data_file = ws.root / "table.csv"
    data_file.write_text("a\n1\n", encoding="utf-8")
    fig_file = ws.root / "fig.png"
    fig_file.write_bytes(b"PNG")

    art = ws.register_artifact("p-e02", path="table.csv", role="analysis")["id"]
    fig = ws.register_artifact("p-e02", path="fig.png", role="figure")["id"]
    dep_art = ws.add_dependency(
        "p-e02",
        upstream_kind="artifact",
        upstream_id=art,
        downstream_kind="figure",
        downstream_id=fig,
        relation="renders",
        note="initial",
    )

    # 1) Analysis record updated -> hash-only relink bumps projectRevision AND clears stale reasons
    an_id = ws.add_record(
        "p-e02",
        kind="analysis",
        data={
            "question": "Does R2 hold?",
            "method": "Cross-validation",
            "result": "R2=0.91",
            "limitation": "Synthetic subset",
        },
    )["id"]
    dep_an = ws.add_dependency(
        "p-e02",
        upstream_kind="analysis",
        upstream_id=an_id,
        downstream_kind="figure",
        downstream_id=fig,
        relation="feeds",
        note="initial",
    )
    with ws.db(write=True) as db:
        row = db.execute("SELECT body FROM records WHERE project=? AND id=?", ("p-e02", an_id)).fetchone()
        rec_body = json.loads(row[0])
        rec_body["result"] = "R2=0.95"
        db.execute("UPDATE records SET body=? WHERE project=? AND id=?", (json.dumps(rec_body), "p-e02", an_id))
    rev_before = ws.project_revision("p-e02")
    res_hash = ws.relink_dependency("p-e02", dep_an["id"])
    rev_after = ws.project_revision("p-e02")
    assert res_hash["relinked"] is False
    assert res_hash["hash_updated"] is True
    assert res_hash["noop_reason"] is None
    assert res_hash["remaining_stale_reasons"] == []
    assert rev_after != rev_before

    # Immediate repeat relink is a no-op with clear noop_reason="already_current"
    res_repeat = ws.relink_dependency("p-e02", dep_an["id"])
    assert res_repeat["relinked"] is False
    assert res_repeat["hash_updated"] is False
    assert res_repeat["noop_reason"] == "already_current"
    assert res_repeat["remaining_stale_reasons"] == []

    # 2) In-place artifact edit without re-registration -> hash-only edge update bumps revision,
    # while remaining_stale_reasons explains artifact itself is still modified relative to registered sha256
    data_file.write_text("a\n2\n", encoding="utf-8")
    rev_art_before = ws.project_revision("p-e02")
    res_art_hash = ws.relink_dependency("p-e02", dep_art["id"])
    rev_art_after = ws.project_revision("p-e02")
    assert res_art_hash["relinked"] is False
    assert res_art_hash["hash_updated"] is True
    assert res_art_hash["noop_reason"] is None
    assert "artifact_modified_or_missing" in res_art_hash["remaining_stale_reasons"]
    assert rev_art_after != rev_art_before
    res_art_repeat = ws.relink_dependency("p-e02", dep_art["id"])
    assert res_art_repeat["relinked"] is False
    assert res_art_repeat["hash_updated"] is False
    assert res_art_repeat["noop_reason"] == "artifact_modified_or_missing"

    # Archived source dependency -> noop_reason="upstream_archived" & remaining_stale_reasons
    src = ws.add_record("p-e02", kind="source", data={"title": "Arch Src", "locator": "https://doi.org/10.1/a"})["id"]
    dep_src = ws.add_dependency(
        "p-e02",
        upstream_kind="source",
        upstream_id=src,
        downstream_kind="figure",
        downstream_id=fig,
        relation="supports",
    )
    ws.add_record("p-e02", kind="source_curation", data={"source_id": src, "archived": True})
    res_arch = ws.relink_dependency("p-e02", dep_src["id"])
    assert res_arch["relinked"] is False
    assert res_arch["hash_updated"] is False
    assert res_arch["noop_reason"] == "upstream_archived"
    assert "upstream_archived" in res_arch["remaining_stale_reasons"]

    # Claim & Run upstream dependencies -> noop_reason="claim" / "run"
    claim_id = ws.add_record("p-e02", kind="claim", data={"text": "C1", "source_ids": [src]})["id"]
    dep_claim = ws.add_dependency(
        "p-e02",
        upstream_kind="claim",
        upstream_id=claim_id,
        downstream_kind="figure",
        downstream_id=fig,
        relation="supports",
    )
    res_claim = ws.relink_dependency("p-e02", dep_claim["id"])
    assert res_claim["relinked"] is False
    assert res_claim["hash_updated"] is False
    assert res_claim["noop_reason"] == "claim"
    assert "claim_source" in res_claim["remaining_stale_reasons"]

    dep_run = ws.add_dependency(
        "p-e02",
        upstream_kind="run",
        upstream_id="run-1",
        downstream_kind="claim",
        downstream_id=claim_id,
        relation="validates",
    )
    res_run = ws.relink_dependency("p-e02", dep_run["id"])
    assert res_run["relinked"] is False
    assert res_run["hash_updated"] is False
    assert res_run["noop_reason"] == "run"


# ---------------------------------------------------------------------------
# 2. E04, E05 & E16: upload_notebooklm duplicate vs collision, export manifest
#    write_status/counts, and empty summary preserving original abstract
# ---------------------------------------------------------------------------


def test_e04_e05_e16_sync_hooks_collisions_manifest_and_abstract_preservation(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-e04", title="NLM & Obsidian Parity", archetype="review")
    s_verified = ws.add_record(
        "p-e04",
        kind="source",
        data={
            "title": "Verified Paper",
            "locator": "https://doi.org/10.1000/ver",
            "doi": "10.1000/ver",
            "abstract": "Original abstract stays intact.",
        },
    )
    s_collide = ws.add_record(
        "p-e04",
        kind="source",
        data={
            "title": "Pre-existing Remote Title",
            "locator": "https://doi.org/10.1000/col",
            "doi": "10.1000/col",
            "abstract": "Original collide abstract.",
        },
    )
    # E16: empty curation summary MUST NOT blank original abstract
    ws.add_record("p-e04", kind="source_curation", data={"source_id": s_verified["id"], "summary": ""})
    ws.add_record("p-e04", kind="source_curation", data={"source_id": s_collide["id"], "summary": "   "})

    kb_root = tmp_path / "kb"
    nlm_dir = kb_root / ".research_hub" / "nlm_sessions"
    nlm_dir.mkdir(parents=True)
    (nlm_dir / "state.json").write_text('{"cookies": [{"name": "SID", "value": "demo"}]}', encoding="utf-8")
    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"knowledge_base": {"root": str(kb_root)}}), encoding="utf-8")

    hooks = sync_hooks_mod.WorkspaceSyncHooks(ws, integrations_mod.LocalIntegrationsManager(cfg))

    # Check E16 in both sync_hooks and analytics
    _, curated, _, _ = hooks._load_curated_sources("p-e04")
    cur_map = {r["id"]: r["data"] for r in curated}
    assert cur_map[s_verified["id"]]["abstract"] == "Original abstract stays intact."
    assert cur_map[s_collide["id"]]["abstract"] == "Original collide abstract."
    from research_hub.workspace.analytics import _curated_sources

    cur_analytics = {r["id"]: r["data"] for r in _curated_sources(ws.records("p-e04"))}
    assert cur_analytics[s_verified["id"]]["abstract"] == "Original abstract stays intact."
    assert cur_analytics[s_collide["id"]]["abstract"] == "Original collide abstract."
    flow = compute_project_flow_summary(ws, "p-e04")
    assert flow["prisma"]["total_active"] == 2
    bib = export_project_citations(ws, "p-e04", fmt="bibtex")["content"]
    assert "Verified Paper" in bib

    # E05: Obsidian pack & NotebookLM bundle manifest metadata + preserved user edit
    obs1 = hooks.pack_obsidian("p-e04")
    assert obs1["written_count"] == 3  # 2 notes + 1 .base
    assert obs1["preserved_count"] == 0
    obs_manifest = json.loads((ws.root / obs1["manifest_file"]).read_text(encoding="utf-8"))
    assert obs_manifest["written_count"] == 3
    assert obs_manifest["preserved_count"] == 0
    assert all(n["write_status"] == "written" and n["matches_rendered_content"] is True for n in obs_manifest["notes"])
    assert all(n["desired_revision_sha256"] and n["actual_file_sha256"] for n in obs_manifest["notes"])

    edited_note = ws.root / obs1["note_files"][0]
    edited_note.write_text(edited_note.read_text(encoding="utf-8") + "\nUser edit\n", encoding="utf-8")
    expected_edited_sha = file_hash(edited_note)
    obs2 = hooks.pack_obsidian("p-e04")
    assert obs2["preserved_count"] == 1
    assert obs2["written_count"] == 2
    obs_manifest2 = json.loads((ws.root / obs2["manifest_file"]).read_text(encoding="utf-8"))
    assert obs_manifest2["preserved_count"] == 1
    assert obs_manifest2["written_count"] == 2
    note0 = obs_manifest2["notes"][0]
    assert note0["write_status"] == "preserved_user_edit"
    assert note0["actual_file_sha256"] == expected_edited_sha
    assert note0["matches_rendered_content"] is False
    assert note0["desired_revision_sha256"]

    # NotebookLM bundle manifest metadata
    nlm_b1 = hooks.bundle_notebooklm("p-e04")
    assert nlm_b1["written_count"] == 3  # 2 sources + 1 pack
    assert nlm_b1["preserved_count"] == 0
    nlm_pack = ws.root / nlm_b1["pack_file"]
    nlm_pack.write_text(nlm_pack.read_text(encoding="utf-8") + "\nCustom note\n", encoding="utf-8")
    nlm_b2 = hooks.bundle_notebooklm("p-e04")
    assert nlm_b2["preserved_count"] == 1
    assert nlm_b2["written_count"] == 2
    nlm_manifest = json.loads((ws.root / nlm_b2["manifest_file"]).read_text(encoding="utf-8"))
    assert nlm_manifest["pack_write_status"] == "preserved_user_edit"
    assert nlm_manifest["pack_matches_rendered_content"] is False
    assert nlm_manifest["written_count"] == 2
    assert nlm_manifest["preserved_count"] == 1

    # E04: upload_notebooklm distinguishes verified duplicates vs title-only collisions
    monkeypatch.setattr(nlm_auth_mod, "ensure_session_health", lambda sf: {"ok": True})
    remote_sources = [SimpleNamespace(id="nlm-collision-id", title="Pre-existing Remote Title")]

    class _FakeNlm:
        def __init__(self, sf, headless=True, timeout_sec=120):
            pass

        def resolve_project_notebook(self, title: str, locked_notebook_id: str = ""):
            return SimpleNamespace(notebook_id="nb-e04", name=title, url="https://notebooklm.google.com/notebook/nb-e04")

        def list_sources(self, notebook_id: str):
            return list(remote_sources)

        def upload_source(self, notebook_id: str, *, text: str, title: str):
            new_id = f"nlm-{len(remote_sources) + 1}"
            remote_sources.append(SimpleNamespace(id=new_id, title=title))
            return SimpleNamespace(ok=True, source_id=new_id, error="")

        def close(self):
            pass

    monkeypatch.setattr(nlm_client_mod, "NotebookLMClient", _FakeNlm)

    up1 = hooks.upload_notebooklm("p-e04", {})
    assert up1["uploaded_count"] == 1
    assert up1["skipped_duplicates"] == 1
    assert up1["verified_duplicates"] == 0
    assert up1["title_collision_skipped"] == 1
    assert len(up1["possible_duplicates"]) == 1
    assert up1["possible_duplicates"][0]["title"] == "Pre-existing Remote Title"
    assert up1["possible_duplicates"][0]["doi"] == "10.1000/col"

    # Second upload: s_verified is now a verified duplicate (prev_nlm_id + revision_sha256 match)
    up2 = hooks.upload_notebooklm("p-e04", {})
    assert up2["uploaded_count"] == 0
    assert up2["skipped_duplicates"] == 2
    assert up2["verified_duplicates"] == 1
    assert up2["title_collision_skipped"] == 1

    # Third upload: s_verified's curation summary changes WITHOUT changing title ->
    # id_confirmed=True + prev_rev != rev_sha must re-upload instead of skipping as title collision!
    ws.add_record("p-e04", kind="source_curation", data={"source_id": s_verified["id"], "summary": "Updated summary"})
    up3 = hooks.upload_notebooklm("p-e04", {})
    assert up3["uploaded_count"] == 1
    assert up3["title_collision_skipped"] == 1  # only s_collide skipped as title collision
    assert [u["source_id"] for u in up3["uploaded_sources"] if u["title"] == "Verified Paper"] == [s_verified["id"]]


# ---------------------------------------------------------------------------
# 3. E11: True sequential fallback & daemon thread clean exit
# ---------------------------------------------------------------------------


def test_e11_bootstrap_sequential_fallback_never_hits_crossref_unnecessarily(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-e11", title="E11 Bootstrap", archetype="review")

    calls: list[str] = []

    def _fake_search(backend_name: str, query: str, limit: int):
        calls.append(backend_name)
        if backend_name == "openalex":
            return [SearchResult(title="OA Paper", doi="10.1000/oa1", year=2025, venue="JoH", abstract="Abs")]
        raise AssertionError("Crossref must not be called when OpenAlex succeeds")

    monkeypatch.setattr(bootstrap_mod, "_search_backend", _fake_search)
    res_ok = bootstrap_project_topic(ws, "p-e11", query="hydrology", limit=5)
    assert res_ok["ok"] is True
    assert res_ok["provider"] == "openalex"
    assert calls == ["openalex"]

    # If OpenAlex returns 0 hits, Crossref IS queried sequentially
    calls.clear()

    def _fake_fallback(backend_name: str, query: str, limit: int):
        calls.append(backend_name)
        if backend_name == "openalex":
            return []
        return [SearchResult(title="CR Paper", doi="10.1000/cr1", year=2025, venue="WRR", abstract="Abs")]

    monkeypatch.setattr(bootstrap_mod, "_search_backend", _fake_fallback)
    res_fb = bootstrap_project_topic(ws, "p-e11", query="hydrology fallback", limit=5)
    assert res_fb["ok"] is True
    assert res_fb["provider"] == "crossref"
    assert calls == ["openalex", "crossref"]


def test_e11_bootstrap_late_timed_out_openalex_does_not_overwrite_crossref(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-e11-race", title="E11 Race", archetype="review")
    monkeypatch.setattr(bootstrap_mod, "_BOOTSTRAP_PROVIDER_TIMEOUT_S", 0.35)

    cr_started = threading.Event()
    oa_finished = threading.Event()

    def _racy_search(backend_name: str, query: str, limit: int):
        if backend_name == "openalex":
            # Wait until Crossref has started, then finish before Crossref returns
            cr_started.wait(timeout=2.0)
            oa_finished.set()
            return [SearchResult(title="Stale OA", doi="10.1000/stale-oa", year=2025, venue="OA", abstract="Abs")]
        cr_started.set()
        oa_finished.wait(timeout=2.0)
        time.sleep(0.02)  # Stay well below 0.35s timeout while letting OpenAlex thread finish
        return [SearchResult(title="Fresh CR", doi="10.1000/fresh-cr", year=2025, venue="CR", abstract="Abs")]

    monkeypatch.setattr(bootstrap_mod, "_search_backend", _racy_search)
    res = bootstrap_project_topic(ws, "p-e11-race", query="race test", limit=3)
    assert res["ok"] is True
    assert res["provider"] == "crossref"
    assert res["added_count"] == 1
    srcs = [r for r in ws.records("p-e11-race") if r["kind"] == "source"]
    assert len(srcs) == 1 and srcs[0]["data"]["title"] == "Fresh CR"


def test_e11_bootstrap_daemon_thread_timeout_exits_subprocess_cleanly(tmp_path: Path):
    script = (
        "import time\n"
        "import research_hub.workspace.bootstrap as bm\n"
        "from research_hub.workspace.core import Workspace\n"
        "from research_hub.search.base import SearchResult\n"
        "bm._BOOTSTRAP_PROVIDER_TIMEOUT_S = 0.08\n"
        "def fake_search(provider, q, limit):\n"
        "    if provider == 'openalex':\n"
        "        time.sleep(3.0)\n"
        "        return []\n"
        "    return [SearchResult(title='CR Fast', doi='10.1000/fast', year=2025, venue='V', abstract='A')]\n"
        "bm._search_backend = fake_search\n"
        f"ws = Workspace({str(tmp_path / 'ws')!r})\n"
        "ws.create_project(id='p1', title='P1')\n"
        "res = bm.bootstrap_project_topic(ws, 'p1', query='floods', limit=2)\n"
        "assert res['ok'] is True and res['provider'] == 'crossref'\n"
    )
    started = time.monotonic()
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=5)
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, proc.stderr
    assert elapsed < 1.5


# ---------------------------------------------------------------------------
# 4. E12: DOI exact match, CJK literal substring search, narrowed FTS5 catch
# ---------------------------------------------------------------------------


def test_e12_search_records_doi_exact_cjk_literal_and_narrowed_fts_error(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-e12", title="E12 Search")

    s_doi_short = ws.add_record(
        "p-e12",
        kind="source",
        data={"title": "Short DOI", "locator": "https://doi.org/10.1000/12", "doi": "10.1000/12"},
    )
    s_doi_long = ws.add_record(
        "p-e12",
        kind="source",
        data={"title": "Longer DOI", "locator": "https://doi.org/10.1000/123", "doi": "10.1000/123"},
    )
    s_cjk = ws.add_record(
        "p-e12",
        kind="source",
        data={"title": "台灣流域洪澇模擬研究", "locator": "https://example.org/tw", "summary": "都市淹水韌性評估"},
    )

    # Normalized exact DOI match (never prefix-matches 10.1000/123)
    for q in ("10.1000/12", "https://doi.org/10.1000/12", "DOI:10.1000/12"):
        hits = ws.search_records("p-e12", q)
        assert [h["id"] for h in hits] == [s_doi_short["id"]]

    hits_long = ws.search_records("p-e12", "http://dx.doi.org/10.1000/123")
    assert [h["id"] for h in hits_long] == [s_doi_long["id"]]

    # CJK substring match works even though FTS5 unicode61 indexes contiguous CJK as one token
    assert [h["id"] for h in ws.search_records("p-e12", "洪澇")] == [s_cjk["id"]]
    assert [h["id"] for h in ws.search_records("p-e12", "韌性")] == [s_cjk["id"]]

    # Narrowed OperationalError handling on FTS5 init
    class _FakeConn:
        def __init__(self, msg: str):
            self.msg = msg

        def execute(self, sql: str, *args, **kwargs):
            if "fts5" in sql:
                raise sqlite3.OperationalError(self.msg)
            return SimpleNamespace(fetchone=lambda: None)

    # Missing fts5 module degrades gracefully
    Workspace._ensure_records_fts(_FakeConn("no such module: fts5"))  # type: ignore[arg-type]
    # Non-FTS5 operational error propagates instead of being swallowed
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        Workspace._ensure_records_fts(_FakeConn("database is locked"))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 5. E15: snapshot() loads once and hashes each file once across 50 tasks x 1000 sources,
#    while write/approval/import paths still re-hash fresh from disk
# ---------------------------------------------------------------------------


def test_e15_snapshot_preloads_once_and_write_paths_still_rehash_fresh(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-e15", title="E15 Scale", archetype="review")

    ev_file = ws.root / "evidence.md"
    ev_file.write_text("# Evidence\nKey point.\n", encoding="utf-8")
    ws.register_artifact("p-e15", path="evidence.md", role="evidence")

    # Bulk insert 1,000 sources cleanly
    with ws.db(write=True) as db:
        for i in range(1000):
            rec = {"title": f"Paper {i:04d}", "locator": f"https://doi.org/10.1000/p{i}", "recorded_at": "2026-01-01T00:00:00Z"}
            db.execute(
                "INSERT INTO records VALUES (?,?,?,?)",
                (f"src-{i:04d}", "p-e15", "source", encoded(rec)),
            )

    tasks = TaskService(ws)
    for _ in range(50):
        tasks.create("p-e15", operation="synthesize")

    hash_calls: list[str] = []
    orig_file_hash = core_mod.file_hash
    orig_tasks_file_hash = sys.modules["research_hub.workspace.tasks"].file_hash

    def _counted_file_hash(path: Path) -> str:
        hash_calls.append(Path(path).name)
        return orig_file_hash(path)

    counts = {"db": 0, "records_db": 0, "records": 0, "artifacts": 0}
    orig_db = ws.db
    orig_records_from_db = ws._records_from_db
    orig_records = ws.records
    orig_artifacts = ws.artifacts

    monkeypatch.setattr(core_mod, "file_hash", _counted_file_hash)
    monkeypatch.setattr(sys.modules["research_hub.workspace.tasks"], "file_hash", _counted_file_hash)
    monkeypatch.setattr(ws, "db", lambda **kw: (counts.__setitem__("db", counts["db"] + 1) or orig_db(**kw)))
    monkeypatch.setattr(ws, "_records_from_db", lambda db, pid: (counts.__setitem__("records_db", counts["records_db"] + 1) or orig_records_from_db(db, pid)))
    monkeypatch.setattr(ws, "records", lambda pid: (counts.__setitem__("records", counts["records"] + 1) or orig_records(pid)))
    monkeypatch.setattr(ws, "artifacts", lambda pid, **kw: (counts.__setitem__("artifacts", counts["artifacts"] + 1) or orig_artifacts(pid, **kw)))

    snap = ws.snapshot("p-e15")
    assert snap["ok"] is True
    assert len(snap["tasks"]) == 50
    assert counts["db"] == 1
    assert counts["records_db"] + counts["records"] == 1
    assert counts["artifacts"] == 1
    assert hash_calls.count("evidence.md") == 1

    # Write/import path MUST re-hash fresh from disk and detect tampering!
    monkeypatch.setattr(core_mod, "file_hash", orig_file_hash)
    monkeypatch.setattr(sys.modules["research_hub.workspace.tasks"], "file_hash", orig_tasks_file_hash)
    t0 = snap["tasks"][0]
    ev_file.write_text("# Evidence\nModified after preparation!\n", encoding="utf-8")
    with pytest.raises(WorkspaceError) as exc_stale:
        tasks.import_result(
            t0["id"],
            prose="Should fail due to stale evidence",
            input_hash=digest(t0["request"]),
        )
    assert exc_stale.value.code == "stale_input"


# ---------------------------------------------------------------------------
# 6. E18: Read-only lookup_doi + POST /projects/<id>/lookup-doi (0 DB writes)
# ---------------------------------------------------------------------------


def test_e18_lookup_doi_read_only_with_openalex_fallback(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-e18", title="E18 DOI Lookup")

    class _MockCrossref:
        def __init__(self, **_kwargs):
            pass

        def get_paper(self, doi: str):
            if doi == "10.1000/cr-hit":
                return SearchResult(
                    title="Crossref Direct Hit",
                    doi=doi,
                    authors=["Alice Smith"],
                    year=2025,
                    venue="JoH",
                    abstract="Direct abstract",
                )
            return None

    class _MockOpenAlex:
        def __init__(self, **_kwargs):
            pass

        def get_paper(self, doi: str):
            if doi == "10.1000/oa-hit":
                return SearchResult(
                    title="OpenAlex Fallback Hit",
                    doi=doi,
                    authors=["Bob Lee"],
                    year=2024,
                    venue="WRR",
                    abstract="",
                )
            return None

    monkeypatch.setattr(crossref_mod, "CrossrefBackend", _MockCrossref)
    monkeypatch.setattr(openalex_mod, "OpenAlexBackend", _MockOpenAlex)

    rev_before = ws.project_revision("p-e18")
    server = WorkspaceServer(ws.root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        csrf = _fetch_csrf(base)

        c1, r1 = _post_json(f"{base}/api/v1/projects/p-e18/lookup-doi", {"doi": "https://doi.org/10.1000/CR-HIT"}, csrf=csrf, origin=base)
        assert c1 == 200 and r1["ok"] is True and r1["found"] is True and r1["provider"] == "crossref"
        assert r1["result"]["title"] == "Crossref Direct Hit"
        assert r1["result"]["reading_scope"] == "abstract-only"

        c2, r2 = _post_json(f"{base}/api/v1/projects/p-e18/lookup-doi", {"doi": "doi:10.1000/oa-hit"}, csrf=csrf, origin=base)
        assert c2 == 200 and r2["ok"] is True and r2["found"] is True and r2["provider"] == "openalex"
        assert r2["result"]["reading_scope"] == "metadata-only"

        c3, r3 = _post_json(f"{base}/api/v1/projects/p-e18/lookup-doi", {"doi": "10.1000/missing"}, csrf=csrf, origin=base)
        assert c3 == 200 and r3["ok"] is True and r3["found"] is False and r3["result"] is None

        c_bad, _ = _post_json(f"{base}/api/v1/projects/p-e18/lookup-doi", {"doi": "not-a-doi"}, csrf=csrf, origin=base)
        assert c_bad == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert ws.project_revision("p-e18") == rev_before
    assert [r for r in ws.records("p-e18") if r["kind"] == "search"] == []


def test_e18_lookup_doi_http_200_malformed_json_reports_provider_unavailable(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-e18-bad", title="E18 Malformed JSON")
    from research_hub.workspace.service import WorkspaceService

    class _BadJsonCrossref(crossref_mod.CrossrefBackend):
        def _request(self, *args, **kwargs):
            return SimpleNamespace(
                status_code=200,
                raise_for_status=lambda: None,
                json=lambda: (_ for _ in ()).throw(ValueError("bad json")),
            )

    class _MissingOpenAlex(openalex_mod.OpenAlexBackend):
        def _request(self, *args, **kwargs):
            return SimpleNamespace(status_code=404)

    monkeypatch.setattr(crossref_mod, "CrossrefBackend", _BadJsonCrossref)
    monkeypatch.setattr(openalex_mod, "OpenAlexBackend", _MissingOpenAlex)
    degraded = WorkspaceService(ws.root).lookup_doi("p-e18-bad", doi="10.1000/bad-json")
    assert degraded["ok"] is False and degraded["code"] == "provider_unavailable"


# ---------------------------------------------------------------------------
# 7. E21 & E22: install --mcp --workspace-root, serve exempt, shared open parser,
#    and cli.py source curate-batch/screen-batch dispatch
# ---------------------------------------------------------------------------


def test_e21_e22_mcp_workspace_root_serve_exempt_open_parser_and_source_dispatch(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    ws_dir = tmp_path / "my-ws"
    ws_dir.mkdir()

    # JSON host (--platform antigravity --workspace-root)
    rc_ag = legacy_cli_mod.main(["install", "--mcp", "--platform", "antigravity", "--workspace-root", str(ws_dir)])
    assert rc_ag == 0
    ag_cfg = json.loads((tmp_path / "home" / ".gemini" / "antigravity" / "mcp_config.json").read_text(encoding="utf-8"))
    assert ag_cfg["mcpServers"]["research-hub"] == {
        "command": "research-hub-mcp",
        "args": ["--root", str(ws_dir.resolve())],
    }

    # TOML host (--platform codex --workspace-root) preserves extra keys, subtables, & Windows backslashes
    codex_cfg_path = tmp_path / "home" / ".codex" / "config.toml"
    codex_cfg_path.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg_path.write_text(
        '[mcp_servers.research-hub]\n'
        'command = "research-hub"\n'
        'args = [\n  "serve",\n]\n'
        'startup_timeout_sec = 45\n'
        '\n'
        '[mcp_servers.research-hub.env]\n'
        'CUSTOM_FLAG = "1"\n',
        encoding="utf-8",
    )
    rc_cx = legacy_cli_mod.main(["install", "--mcp", "--platform", "codex", "--workspace-root", str(ws_dir)])
    assert rc_cx == 0
    codex_parsed = tomllib.loads(codex_cfg_path.read_text(encoding="utf-8"))
    assert codex_parsed["mcp_servers"]["research-hub"]["command"] == "research-hub-mcp"
    assert codex_parsed["mcp_servers"]["research-hub"]["args"] == ["--root", str(ws_dir.resolve())]
    assert codex_parsed["mcp_servers"]["research-hub"]["startup_timeout_sec"] == 45
    assert codex_parsed["mcp_servers"]["research-hub"]["env"] == {"CUSTOM_FLAG": "1"}

    # Re-running with same --workspace-root is idempotent even with extra keys
    capsys.readouterr()
    assert legacy_cli_mod.main(["install", "--mcp", "--platform", "codex", "--workspace-root", str(ws_dir)]) == 0
    assert "No changes made." in capsys.readouterr().out

    # JSON host preserves existing extra keys (`env`, `timeout`) when updating --workspace-root
    ag_cfg_path = tmp_path / "home" / ".gemini" / "antigravity" / "mcp_config.json"
    ag_cfg["mcpServers"]["research-hub"]["env"] = {"RH_ENV": "keep"}
    ag_cfg_path.write_text(json.dumps(ag_cfg, indent=2), encoding="utf-8")
    ws_dir2 = tmp_path / "my-ws-2"
    ws_dir2.mkdir()
    assert legacy_cli_mod.main(["install", "--mcp", "--platform", "antigravity", "--workspace-root", str(ws_dir2)]) == 0
    ag_cfg2 = json.loads(ag_cfg_path.read_text(encoding="utf-8"))
    assert ag_cfg2["mcpServers"]["research-hub"] == {
        "command": "research-hub-mcp",
        "args": ["--root", str(ws_dir2.resolve())],
        "env": {"RH_ENV": "keep"},
    }

    # `research-hub serve` works without config.json
    served: list[dict] = []
    _serve_stub = lambda args, cfg: served.append({"args": args}) or 0
    monkeypatch.setattr("research_hub.cli_maintenance._cmd_serve", _serve_stub)
    monkeypatch.setattr(legacy_cli_mod, "_cmd_serve", _serve_stub)
    monkeypatch.setattr(legacy_cli_mod, "require_config", lambda: pytest.fail("serve MCP must not call require_config()"))
    assert legacy_cli_mod.main(["serve"]) == 0
    assert len(served) == 1

    # Shared add_open_parser parity in legacy cli.py
    parsed_open = legacy_cli_mod.build_parser().parse_args(["open", "--dir", str(ws_dir), "--human-approve", "--no-browser"])
    assert parsed_open.root == str(ws_dir)
    assert parsed_open.human_approvals is True
    assert parsed_open.no_browser is True

    # cli.py `source` dispatches curate-batch and screen-batch
    ws = Workspace(ws_dir)
    ws.create_project(id="p-e22", title="E22 CLI")
    s1 = ws.add_record("p-e22", kind="source", data={"title": "S1", "locator": "https://doi.org/10.1/1"})["id"]
    curate_f = tmp_path / "cur.json"
    curate_f.write_text(json.dumps([{"source_id": s1, "category": "Cat"}]), encoding="utf-8")
    capsys.readouterr()
    assert legacy_cli_mod.main(["source", "curate-batch", "--root", str(ws_dir), "--project", "p-e22", "--file", str(curate_f)]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1
    screen_f = tmp_path / "scr.json"
    screen_f.write_text(json.dumps([{"source_id": s1, "decision": "include", "rationale": "Relevant"}]), encoding="utf-8")
    assert legacy_cli_mod.main(["source", "screen-batch", "--root", str(ws_dir), "--project", "p-e22", "--file", str(screen_f)]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1


# ---------------------------------------------------------------------------
# 8. Workspace Hygiene & Cleanup (hygiene.py, REST, CLI)
# ---------------------------------------------------------------------------


def test_workspace_hygiene_dry_run_apply_and_protection_boundaries(tmp_path: Path, monkeypatch, capsys):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-live", title="Live Project", archetype="review")
    ws.create_project(id="p-del", title="To Be Deleted", archetype="review")

    # Active evidence, artifact, manuscript (PROTECTED)
    ev = ws.root / "notes.md"
    ev.write_text("# Evidence\nKeep me.\n", encoding="utf-8")
    ms = ws.root / "manuscript.md"
    ms.write_text("# Draft\nKeep me.\n", encoding="utf-8")
    ws.register_artifact("p-live", path="notes.md", role="evidence")
    ws.register_artifact("p-live", path="manuscript.md", role="main_manuscript")
    s1 = ws.add_record("p-live", kind="source", data={"title": "S1", "locator": "https://doi.org/10.1/s1"})["id"]

    # Create 30 search records -> latest 25 kept, 5 reclaimable
    with ws.db(write=True) as db:
        for i in range(30):
            db.execute(
                "INSERT INTO records VALUES (?,?,?,?)",
                (f"srch-{i:02d}", "p-live", "search", encoded({"query": f"q{i}", "retrieved_at": f"2026-01-{i+1:02d}T00:00:00Z"})),
            )

    # Stale lock >24h vs fresh lock <24h
    locks_dir = ws.root / ".research" / ".locks"
    locks_dir.mkdir(parents=True, exist_ok=True)
    old_lock = locks_dir / "old.lock"
    old_lock.write_text("", encoding="utf-8")
    old_time = time.time() - 48 * 3600
    os.utime(old_lock, (old_time, old_time))
    fresh_lock = locks_dir / "fresh.lock"
    fresh_lock.write_text("", encoding="utf-8")

    # Tasks: 1 old completed (>14d) with proposal & packet, 1 recent completed (<14d), 1 pending
    tasks = TaskService(ws)
    t_old = tasks.create("p-live", operation="synthesize", selected_source_ids=[s1])
    tasks.handoff(t_old["id"])
    prop_old = ws.root / f"proposals/{t_old['id']}-exec.md"
    prop_old.parent.mkdir(parents=True, exist_ok=True)
    prop_old.write_text("# Proposal\nMust survive cleanup.\n", encoding="utf-8")
    t_old_done = tasks.import_result(
        t_old["id"],
        prose="Done",
        artifacts=[{"path": f"proposals/{t_old['id']}-exec.md", "sha256": file_hash(prop_old)}],
        input_hash=digest(t_old["request"]),
    )
    tasks.decide(t_old_done["id"], outcome="accept", actor="Wenyu", rationale="Ok", action_hash=t_old_done["action_hash"], proof=_LOCAL_HUMAN)
    pkt_old = ws.root / f".research/tasks/{t_old['id']}/packet.json"
    old_pkt_ts = time.time() - 20 * 86400
    os.utime(pkt_old, (old_pkt_ts, old_pkt_ts))

    t_recent = tasks.create("p-live", operation="synthesize", selected_source_ids=[s1])
    tasks.handoff(t_recent["id"])
    t_recent_done = tasks.import_result(t_recent["id"], prose="Recent", input_hash=digest(t_recent["request"]))
    tasks.decide(t_recent_done["id"], outcome="accept", actor="Wenyu", rationale="Ok", action_hash=t_recent_done["action_hash"], proof=_LOCAL_HUMAN)
    pkt_recent = ws.root / f".research/tasks/{t_recent['id']}/packet.json"

    t_pending = tasks.create("p-live", operation="synthesize", selected_source_ids=[s1])
    tasks.handoff(t_pending["id"])
    pkt_pending = ws.root / f".research/tasks/{t_pending['id']}/packet.json"
    os.utime(pkt_pending, (old_pkt_ts, old_pkt_ts))  # even if old mtime, pending packet is PROTECTED

    # Deliveries: 2 completed for p-live -> older ZIP is superseded, latest ZIP is PROTECTED
    actions = ActionService(ws)
    cand1 = ws.root / "cand1.md"
    cand1.write_text("C1", encoding="utf-8")
    t_d1 = tasks.create("p-live", operation="synthesize", selected_source_ids=[s1])
    t_d1 = tasks.import_result(t_d1["id"], prose="P1", artifacts=[{"path": "cand1.md", "sha256": file_hash(cand1)}], input_hash=digest(t_d1["request"]))
    t_d1 = tasks.decide(t_d1["id"], outcome="accept", actor="Wenyu", rationale="Ok", action_hash=t_d1["action_hash"], proof=_LOCAL_HUMAN)
    a1 = actions.prepare_delivery("p-live", task_ids=[t_d1["id"]])
    actions.decide(a1["id"], outcome="accept", actor="Wenyu", rationale="D1", action_hash=a1["action_hash"], proof=_LOCAL_HUMAN)
    actions.execute(a1["id"])

    cand2 = ws.root / "cand2.md"
    cand2.write_text("C2", encoding="utf-8")
    t_d2 = tasks.create("p-live", operation="synthesize", selected_source_ids=[s1])
    t_d2 = tasks.import_result(t_d2["id"], prose="P2", artifacts=[{"path": "cand2.md", "sha256": file_hash(cand2)}], input_hash=digest(t_d2["request"]))
    t_d2 = tasks.decide(t_d2["id"], outcome="accept", actor="Wenyu", rationale="Ok", action_hash=t_d2["action_hash"], proof=_LOCAL_HUMAN)
    a2 = actions.prepare_delivery("p-live", task_ids=[t_d2["id"]])
    actions.decide(a2["id"], outcome="accept", actor="Wenyu", rationale="D2", action_hash=a2["action_hash"], proof=_LOCAL_HUMAN)
    actions.execute(a2["id"])
    zip_old = ws.root / f".research/deliveries/{a1['id']}.zip"
    zip_latest = ws.root / f".research/deliveries/{a2['id']}.zip"
    assert zip_old.is_file() and zip_latest.is_file()

    # Orphan export for deleted project p-del (with 1 managed untouched file + 1 user-edited file)
    orphan_dir = ws.root / ".research/exports/obsidian-p-del"
    orphan_dir.mkdir(parents=True)
    managed_note = orphan_dir / "01-managed.md"
    managed_note.write_text("managed", encoding="utf-8")
    edited_note = orphan_dir / "02-edited.md"
    edited_note.write_text("user edited content", encoding="utf-8")
    import hashlib
    (orphan_dir / ".hub-export-manifest.json").write_text(
        json.dumps({
            "version": 1,
            "files": {
                "01-managed.md": hashlib.sha256(b"managed").hexdigest(),
                "02-edited.md": hashlib.sha256(b"original before edit").hexdigest(),
            },
        }),
        encoding="utf-8",
    )
    with ws.db(write=True) as db:
        db.execute("DELETE FROM projects WHERE id='p-del'")

    # 1. Dry-run inspection via CLI & REST leaves everything untouched
    rc_dry = cli_entry_mod.main(["workspace", "cleanup", "--root", str(ws.root), "--dry-run", "--json"])
    assert rc_dry == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["ok"] is True and dry["dry_run"] is True and dry["applied"] is False
    assert dry["categories"]["stale_locks"]["count"] == 1
    assert dry["categories"]["superseded_deliveries"]["count"] == 1
    assert dry["categories"]["completed_task_packets"]["count"] == 1
    assert dry["categories"]["stale_search_history"]["count"] == 5
    assert dry["categories"]["orphan_exports"]["count"] == 2  # 01-managed.md + .hub-export-manifest.json
    assert dry["preserved_user_edits"] == [".research/exports/obsidian-p-del/02-edited.md"]
    assert old_lock.exists() and zip_old.exists() and pkt_old.exists() and managed_note.exists()

    # 2. REST GET /workspace/hygiene and POST /workspace/hygiene/cleanup
    server = WorkspaceServer(ws.root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        csrf = _fetch_csrf(base)

        c_ws, body_ws = _get_json(f"{base}/api/v1/workspace")
        assert c_ws == 200 and body_ws["workspace_root"] == str(ws.root)

        c_get, body_get = _get_json(f"{base}/api/v1/workspace/hygiene")
        assert c_get == 200 and body_get["dry_run"] is True and body_get["reclaimable_count"] > 0

        # Cleanup requires CSRF
        c_nocsrf, _ = _post_json(f"{base}/api/v1/workspace/hygiene/cleanup", {}, origin=base)
        assert c_nocsrf == 403

        # Safe preview-first default: empty payload previews without deleting
        c_preview, body_preview = _post_json(f"{base}/api/v1/workspace/hygiene/cleanup", {}, csrf=csrf, origin=base)
        assert c_preview == 200
        assert body_preview["ok"] is True
        assert body_preview["dry_run"] is True
        assert body_preview["applied"] is False
        assert old_lock.exists() and zip_old.exists()

        c_apply, body_apply = _post_json(
            f"{base}/api/v1/workspace/hygiene/cleanup", {"dry_run": False}, csrf=csrf, origin=base
        )
        assert c_apply == 200
        assert body_apply["ok"] is True
        assert body_apply["dry_run"] is False
        assert body_apply["applied"] is True
        assert body_apply["deleted_count"] == 10  # 1 lock + 1 zip + 1 packet + 5 searches + 2 orphan export files
        assert body_apply["categories"]["sqlite_optimize"]["optimized"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    # Verify reclaimed items are gone
    assert not old_lock.exists()
    assert not zip_old.exists()
    assert not pkt_old.exists()
    assert not managed_note.exists()
    remaining_searches = [r for r in ws.records("p-live") if r["kind"] == "search"]
    assert len(remaining_searches) == 25

    # Verify ALL protected items survived!
    assert ev.is_file()
    assert ms.is_file()
    assert prop_old.is_file()
    assert fresh_lock.is_file()
    assert pkt_recent.is_file()
    assert pkt_pending.is_file()
    assert zip_latest.is_file()
    assert edited_note.is_file() and edited_note.read_text(encoding="utf-8") == "user edited content"
    # Latest delivery preview & older task output assessment still pass!
    assert actions.preview_delivery("p-live", a2["id"])["ok"] is True
    tasks._check_output_artifacts(tasks.get(t_old_done["id"]))

    # 3. MCP workspace_hygiene tool inspect & safe default dry-run cleanup
    from research_hub.mcp_server import workspace_hygiene
    from research_hub.locks import file_lock

    mcp_insp = workspace_hygiene(str(ws.root), operation="inspect")
    assert mcp_insp["ok"] is True and mcp_insp["dry_run"] is True
    mcp_clean_default = workspace_hygiene(str(ws.root), operation="cleanup")
    assert mcp_clean_default["ok"] is True and mcp_clean_default["dry_run"] is True and mcp_clean_default["applied"] is False

    # 4. Active held lock aged >24h is NEVER unlinked while held, and file_lock refreshes mtime on acquire
    held_lock_target = ws.root / ".research" / ".locks" / "active"
    with file_lock(held_lock_target):
        held_lock_file = Path(str(held_lock_target) + ".lock")
        os.utime(held_lock_file, (time.time() - 48 * 3600, time.time() - 48 * 3600))
        res_held = hygiene_mod.apply_workspace_hygiene(ws, dry_run=False, categories=["stale_locks"])
        assert res_held["deleted_count"] == 0
        assert held_lock_file.is_file()
    with file_lock(held_lock_target):
        assert Path(str(held_lock_target) + ".lock").stat().st_mtime > time.time() - 60

    # 5. Orphan export edited AFTER inspect is NOT deleted during apply (TOCTOU SHA-256 re-verify)
    orphan2 = ws.root / ".research" / "exports" / "obsidian-p-del2"
    orphan2.mkdir(parents=True, exist_ok=True)
    race_note = orphan2 / "01-race.md"
    race_note.write_text("initial managed", encoding="utf-8")
    (orphan2 / ".hub-export-manifest.json").write_text(
        json.dumps({"version": 1, "files": {"01-race.md": hashlib.sha256(b"initial managed").hexdigest()}}),
        encoding="utf-8",
    )
    insp_race = hygiene_mod.inspect_workspace_hygiene(ws, categories=["orphan_exports"])
    assert insp_race["categories"]["orphan_exports"]["count"] == 2
    race_note.write_text("user edited during cleanup window", encoding="utf-8")
    # Inject stale inspect report captured BEFORE the edit to verify apply's pre-unlink SHA-256 re-check
    monkeypatch.setattr(hygiene_mod, "inspect_workspace_hygiene", lambda *a, **kw: insp_race)
    res_race = hygiene_mod.apply_workspace_hygiene(ws, dry_run=False, categories=["orphan_exports"])
    assert race_note.is_file() and race_note.read_text(encoding="utf-8") == "user edited during cleanup window"
    assert (orphan2 / ".hub-export-manifest.json").is_file()
    assert ".research/exports/obsidian-p-del2/01-race.md" in res_race["preserved_user_edits"]
