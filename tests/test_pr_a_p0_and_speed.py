"""Comprehensive P0 contract & P1 speed regression tests for PR A."""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import research_hub.cli_search as cli_search_mod
import research_hub.mcp_server as mcp_server_mod
import research_hub.notebooklm.auth as nlm_auth_mod
import research_hub.notebooklm.client as nlm_client_mod
import research_hub.run_provenance as run_prov_mod
import research_hub.workspace.bootstrap as bootstrap_mod
import research_hub.workspace.integrations as integrations_mod
import research_hub.workspace.sync_hooks as sync_hooks_mod
import research_hub.workspace.writing as writing_mod
from research_hub.run_provenance import record_run_receipt
from research_hub.search.base import SearchResult
from research_hub.workspace.bootstrap import bootstrap_project_topic
from research_hub.workspace.core import Workspace, WorkspaceError, digest, file_hash
from research_hub.workspace.readiness import assess_submission_readiness
from research_hub.workspace.server import WorkspaceServer
from research_hub.workspace.tasks import TaskService, _LOCAL_HUMAN
from research_hub.workspace.writing import (
    PREFIX,
    SCRIPTS,
    WritingAdapter,
    discover_local_writing_adapter,
)
from tests.test_v180_direction_and_plan import _valid_research_plan


@pytest.fixture(autouse=True)
def _isolate_home_and_env(tmp_path: Path, monkeypatch):
    fake_home = tmp_path / "isolated_home"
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
    assert match, "CSRF meta tag not found in /app/"
    return match.group(1)


def _post_json(
    url: str,
    payload: dict,
    *,
    csrf: str | None = None,
    origin: str | None = None,
) -> tuple[int, dict]:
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


def _build_inspecting_adapter(root: Path, *, skill_version: str = "2.0.0-pra") -> WritingAdapter:
    files_content: dict[str, str] = {}
    template = {
        "schema_version": "1.1",
        "project": {"id": "", "title": "", "archetype": "empirical"},
        "artifacts": [],
        "authority_sources": [],
        "contract": {"gap": "", "task": "", "outcomes": [], "questions": [], "contribution": "", "nonclaims": []},
        "alignment": [],
        "sections": [],
        "review_rounds": [],
        "release": {"status": "WORKING", "candidate_artifact_ids": []},
    }
    files_content[PREFIX + "assets/manuscript_state_template.json"] = json.dumps(template)
    operations = {}
    for op_name, script_name in SCRIPTS.items():
        rel = PREFIX + "scripts/" + script_name
        files_content[rel] = (
            "import json, sys\n"
            f"print(json.dumps({{'status': 'PASS', 'operation': '{op_name}', 'argv': sys.argv[1:]}}))\n"
        )
        operations[op_name] = {"script": rel}

    paper_inspector = (
        "import json, pathlib, sys\n"
        "argv = sys.argv[1:]\n"
        "paper_dir = argv[argv.index('--paper-dir') + 1] if '--paper-dir' in argv else None\n"
        "paper_entries = sorted(p.name for p in pathlib.Path(paper_dir).iterdir()) if paper_dir else []\n"
        "if '--workdir' in argv:\n"
        "    wd = pathlib.Path(argv[argv.index('--workdir') + 1])\n"
        "    wd.mkdir(parents=True, exist_ok=True)\n"
        "print(json.dumps({'status': 'PASS', 'paper_dir': paper_dir, 'paper_entries': paper_entries, 'argv': argv}))\n"
    )
    for extra_name in (
        "build_context_envelope.py",
        "run_scoped_manuscript_pass.py",
        "verify_delegate_numbers.py",
        "init_writing_ledger.py",
        "audit_revision_triad.py",
        "manuscript_check.py",
        "apply_verified_pass.py",
        "audit_figure_style.py",
    ):
        files_content[PREFIX + "scripts/" + extra_name] = paper_inspector

    files_hashes: dict[str, str] = {}
    for rel, text in files_content.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        files_hashes[rel] = file_hash(target)

    manifest = {
        "schema_version": 1,
        "id": "academic-writing-skills",
        "adapter_version": "1.0.0",
        "skill_version": skill_version,
        "entrypoints": {"state_template": PREFIX + "assets/manuscript_state_template.json"},
        "operations": operations,
        "files": files_hashes,
    }
    (root / "adapter.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return WritingAdapter(root)


# ---------------------------------------------------------------------------
# P0.1: sql_only WritingAdapter passes empty tempdir as --paper-dir
# ---------------------------------------------------------------------------


def test_p0_1_sql_only_build_envelope_and_scoped_pass_isolate_parent_paper_dir(tmp_path: Path, monkeypatch):
    adapter = _build_inspecting_adapter(tmp_path / "bundle")
    monkeypatch.setenv("RESEARCH_HUB_WRITING_ADAPTER", str(adapter.root))

    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p1", title="Project One", archetype="empirical")
    ws.create_project(id="p2", title="Project Two", archetype="empirical")

    # Put a stray .paper/ next to manuscript_path (ws.root / ".paper") that must NOT leak
    # into p1 when p1's paper_authority is sql_only (multi-project workspace without paper_dir_scope='root').
    stray_paper = ws.root / ".paper"
    stray_paper.mkdir(parents=True, exist_ok=True)
    (stray_paper / "claims.yml").write_text("claims:\n  - id: STRAY\n    text: Must not leak\n", encoding="utf-8")
    (stray_paper / "figures.yml").write_text("figures: []\n", encoding="utf-8")

    manuscript = ws.root / "manuscript.md"
    manuscript.write_text("# 1 Introduction\n\nDraft text.\n", encoding="utf-8")
    ws.register_artifact("p1", path="manuscript.md", role="main_manuscript")

    env_res = adapter.build_envelope(ws, "p1", manuscript="manuscript.md", target="1 Introduction")
    assert env_res["paper_authority"]["status"] == "absent"
    assert env_res["paper_authority"]["scope"] == "sql_only"
    env_report = env_res["report"]
    assert env_report["paper_dir"] is not None
    assert Path(env_report["paper_dir"]).resolve() != stray_paper.resolve()
    assert env_report["paper_entries"] == []
    assert "claims.yml" not in env_report["paper_entries"]

    pass_res = adapter.scoped_pass(ws, "p1", manuscript="manuscript.md", target="1 Introduction")
    assert pass_res["paper_authority"]["status"] == "absent"
    assert pass_res["paper_authority"]["scope"] == "sql_only"
    pass_report = pass_res["report"]
    assert pass_report["paper_dir"] is not None
    assert Path(pass_report["paper_dir"]).resolve() != stray_paper.resolve()
    assert pass_report["paper_entries"] == []


# ---------------------------------------------------------------------------
# P0.2: pack_obsidian / _clean_stale_files manifest + preserve + symlink guard
# ---------------------------------------------------------------------------


def test_p0_2_pack_obsidian_manifest_preserves_custom_and_edited_files_and_blocks_symlinks(
    tmp_path: Path, monkeypatch
):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-obs", title="Obsidian Safety", archetype="review")
    s1 = ws.add_record("p-obs", kind="source", data={"title": "Alpha Source", "locator": "https://doi.org/10.1000/a1", "doi": "10.1000/a1", "year": "2025"})
    s2 = ws.add_record("p-obs", kind="source", data={"title": "Beta Edited", "locator": "https://doi.org/10.1000/b2", "doi": "10.1000/b2", "year": "2025"})
    s3 = ws.add_record("p-obs", kind="source", data={"title": "Gamma Untouched", "locator": "https://doi.org/10.1000/c3", "doi": "10.1000/c3", "year": "2025"})

    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("{}", encoding="utf-8")
    hooks = sync_hooks_mod.WorkspaceSyncHooks(ws, integrations_mod.LocalIntegrationsManager(cfg))

    first = hooks.pack_obsidian("p-obs")
    assert first["note_count"] == 3
    export_dir = ws.root / first["export_dir"]
    manifest_file = export_dir / ".hub-export-manifest.json"
    assert manifest_file.is_file()
    manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest_data["version"] == 1
    assert "p-obs.base" in manifest_data["files"]
    assert len(manifest_data["files"]) == 4

    # Add a researcher-created note AND edit s2's generated note; leave s3's note untouched.
    custom_note = export_dir / "researcher-synthesis-notes.md"
    custom_note.write_text("# My Notes\nHand-authored insight.\n", encoding="utf-8")
    s2_note = next(p for p in export_dir.glob("*.md") if "beta-edited" in p.name)
    s3_note = next(p for p in export_dir.glob("*.md") if "gamma-untouched" in p.name)
    s2_note.write_text(s2_note.read_text(encoding="utf-8") + "\n## Researcher Annotation\nKeep me!\n", encoding="utf-8")

    # Re-pack with only s1 selected -> untouched s3 removed, researcher-created & edited s2 preserved!
    second = hooks.pack_obsidian("p-obs", {"selected_source_ids": [s1["id"]]})
    assert second["note_count"] == 1
    assert custom_note.is_file()
    assert s2_note.is_file()
    assert not s3_note.exists()

    # Manifest updated to reflect only newly generated files
    manifest_after = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert len(manifest_after["files"]) == 2

    # Symlinks inside export_dir must be blocked fail-closed with unsafe_path
    outside = tmp_path / "outside-secret.md"
    outside.write_text("secret\n", encoding="utf-8")
    evil_link = export_dir / "evil-link.md"
    try:
        evil_link.symlink_to(outside)
    except (OSError, NotImplementedError):
        evil_link.write_text("placeholder", encoding="utf-8")
        orig_is_symlink = Path.is_symlink
        monkeypatch.setattr(
            Path,
            "is_symlink",
            lambda self: True if self.name == "evil-link.md" else orig_is_symlink(self),
        )

    with pytest.raises(WorkspaceError) as exc_info:
        hooks.pack_obsidian("p-obs", {"selected_source_ids": [s1["id"]]})
    assert exc_info.value.code == "unsafe_path"


def test_p2_sync_hooks_assert_no_symlinks_blocks_reparse_points(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-rep", title="Reparse Guard", archetype="review")
    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("{}", encoding="utf-8")
    hooks = sync_hooks_mod.WorkspaceSyncHooks(ws, integrations_mod.LocalIntegrationsManager(cfg))

    export_dir = ws.root / ".research" / "exports" / "obsidian" / "p-rep"
    export_dir.mkdir(parents=True, exist_ok=True)
    junction_file = export_dir / "reparse-note.md"
    junction_file.write_text("reparse", encoding="utf-8")

    orig_lstat = Path.lstat

    def _fake_lstat(self: Path):
        st = orig_lstat(self)
        if self.name == "reparse-note.md":
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_file_attributes=getattr(st, "st_file_attributes", 0) | 0x400,
            )
        return st

    monkeypatch.setattr(Path, "lstat", _fake_lstat)
    with pytest.raises(WorkspaceError) as exc_rep:
        hooks._assert_no_symlinks(export_dir)
    assert exc_rep.value.code == "unsafe_path"


# ---------------------------------------------------------------------------
# P0.3: upload_notebooklm revision_conflict (409), nlm_lookup_failed (502), ok (200)
# ---------------------------------------------------------------------------


def test_p0_3_upload_notebooklm_revision_conflict_lookup_failure_and_success(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-nlm", title="NLM Contract", archetype="review")
    s1 = ws.add_record("p-nlm", kind="source", data={"title": "Paper Alpha", "locator": "https://doi.org/10.1000/nlm1", "doi": "10.1000/nlm1", "summary": "S1"})
    s2 = ws.add_record("p-nlm", kind="source", data={"title": "Paper Beta", "locator": "https://doi.org/10.1000/nlm2", "doi": "10.1000/nlm2", "summary": "S2"})

    kb_root = tmp_path / "kb"
    nlm_dir = kb_root / ".research_hub" / "nlm_sessions"
    nlm_dir.mkdir(parents=True, exist_ok=True)
    nlm_state = nlm_dir / "state.json"
    nlm_state.write_text('{"cookies": [{"name": "SID", "value": "demo"}]}', encoding="utf-8")
    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"knowledge_base": {"root": str(kb_root)}}), encoding="utf-8")

    monkeypatch.setattr(nlm_auth_mod, "ensure_session_health", lambda sf: {"ok": True})

    list_behavior = {"mode": "ok"}
    uploaded_calls: list[str] = []

    class _FakeNlmClient:
        def __init__(self, sf, headless=True, timeout_sec=120):
            pass

        def resolve_project_notebook(self, title: str, locked_notebook_id: str = ""):
            return SimpleNamespace(
                notebook_id="nb-123",
                name=title,
                url="https://notebooklm.google.com/notebook/nb-123",
            )

        def list_sources(self, notebook_id: str):
            if list_behavior["mode"] == "error":
                raise RuntimeError("NLM RPC list_sources 503")
            if list_behavior["mode"] == "bad_type":
                return None
            return []

        def upload_source(self, notebook_id: str, *, text: str, title: str):
            uploaded_calls.append(title)
            return SimpleNamespace(ok=True, source_id=f"nlm-src-{len(uploaded_calls)}", error="")

    monkeypatch.setattr(nlm_client_mod, "NotebookLMClient", _FakeNlmClient)

    server = WorkspaceServer(ws.root, port=0, integrations_config=cfg)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        csrf = _fetch_csrf(base)
        url = f"{base}/api/v1/projects/p-nlm/integrations/notebooklm/upload"

        # 1. Stale expected_revision -> 409 revision_conflict
        code_rev, res_rev = _post_json(
            url,
            {
                "selected_source_ids": [s1["id"]],
                "expected_revision": "stale-rev-000",
                "expected_source_ids": [s1["id"]],
            },
            csrf=csrf,
            origin=base,
        )
        assert code_rev == 409
        assert res_rev["code"] == "revision_conflict"
        assert uploaded_calls == []

        # 2. Matching revision, mismatched expected_source_ids -> 409 revision_conflict
        cur_rev = ws.project_revision("p-nlm")
        code_ids, res_ids = _post_json(
            url,
            {
                "selected_source_ids": [s1["id"]],
                "expected_revision": cur_rev,
                "expected_source_ids": [s1["id"], s2["id"]],
            },
            csrf=csrf,
            origin=base,
        )
        assert code_ids == 409
        assert res_ids["code"] == "revision_conflict"
        assert uploaded_calls == []

        # 3. Remote list_sources raises error -> fails closed with 502 nlm_lookup_failed
        list_behavior["mode"] = "error"
        code_err, res_err = _post_json(
            url,
            {
                "selected_source_ids": [s1["id"]],
                "expected_revision": cur_rev,
                "expected_source_ids": [s1["id"]],
            },
            csrf=csrf,
            origin=base,
        )
        assert code_err == 502
        assert res_err["code"] == "nlm_lookup_failed"
        assert uploaded_calls == []

        # 4. Remote list_sources returns None -> also fails closed with 502 nlm_lookup_failed
        list_behavior["mode"] = "bad_type"
        code_none, res_none = _post_json(
            url,
            {
                "selected_source_ids": [s1["id"]],
                "expected_revision": cur_rev,
                "expected_source_ids": [s1["id"]],
            },
            csrf=csrf,
            origin=base,
        )
        assert code_none == 502
        assert res_none["code"] == "nlm_lookup_failed"
        assert uploaded_calls == []

        # 5. Healthy list_sources + matching revision + matching expected_source_ids -> 200 ok
        list_behavior["mode"] = "ok"
        code_ok, res_ok = _post_json(
            url,
            {
                "selected_source_ids": [s1["id"]],
                "expected_revision": cur_rev,
                "expected_source_ids": [s1["id"]],
            },
            csrf=csrf,
            origin=base,
        )
        assert code_ok == 200
        assert res_ok["ok"] is True
        assert res_ok["uploaded_count"] == 1
        assert len(uploaded_calls) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------------------------------------------------------------------------
# P0.4: assess_submission_readiness blocks on question_blockers & ready_for_execution_gate=False
# ---------------------------------------------------------------------------


def test_p0_4_assess_submission_readiness_blocks_on_question_blockers_and_gate_false(tmp_path: Path, monkeypatch):
    adapter = _build_inspecting_adapter(tmp_path / "bundle")
    monkeypatch.setenv("RESEARCH_HUB_WRITING_ADAPTER", str(adapter.root))
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-plan", title="Plan Gate Check", archetype="empirical")

    # Minimal clean setup for the 5 pillars
    in_file = ws.root / "train.csv"
    in_file.write_text("hh,y\n1,0\n", encoding="utf-8")
    out_file = ws.root / "run1_out.csv"
    out_file.write_text("x,y\n1,2\n", encoding="utf-8")
    record_run_receipt(
        ws.root,
        project_id="p-plan",
        run_id="run-001",
        command_or_procedure="python eval.py",
        archetype="empirical",
        primary_endpoint="r2",
        seed=1,
        n_repeats=3,
        inputs=[{"path": "train.csv", "split_role": "test", "entity_key": "hh", "temporal_cutoff": "2024-12-31"}],
        controls={"control_role": "primary", "outcome_polarity": "supporting"},
        outputs=[{"path": "run1_out.csv", "metric_summary": "R2=0.90"}],
    )
    run_sha = file_hash(ws.project_dir("p-plan") / "runs" / "run-001.json")
    (ws.root / "manuscript.md").write_text("# 1 Intro\n\nClaim.\n", encoding="utf-8")
    ws.register_artifact("p-plan", path="manuscript.md", role="main_manuscript")
    (ws.root / "refs.bib").write_text("@article{k2025, title={T}, author={D}, year={2025}}\n", encoding="utf-8")
    ws.register_artifact("p-plan", path="refs.bib", role="evidence")

    paper_dir = ws.project_dir("p-plan") / ".paper"
    paper_dir.mkdir(parents=True, exist_ok=True)
    (paper_dir / "claims.yml").write_text(
        "claims:\n"
        "  - id: C1\n"
        "    text: Confirmed claim.\n"
        "    status: supported\n"
        "    evidence_type: run_receipt\n"
        "    execution_status: completed\n"
        "    scientific_outcome: supporting\n"
        "    evidence_artifacts:\n"
        "      - .research/projects/p-plan/runs/run-001.json\n"
        "    artifact_digests:\n"
        f"      .research/projects/p-plan/runs/run-001.json: {run_sha}\n"
        "    run_ids:\n"
        "      - run-001\n",
        encoding="utf-8",
    )
    (paper_dir / "figures.yml").write_text("figures: []\ntables: []\n", encoding="utf-8")
    adapter.bind(ws, "p-plan")

    tasks = TaskService(ws)
    t = tasks.create("p-plan", operation="review")
    cand = ws.root / "candidate.md"
    cand.write_text("# 1 Intro\n\nClaim.\n", encoding="utf-8")
    t = tasks.import_result(
        t["id"],
        prose="Review candidate",
        artifacts=[{"path": "candidate.md", "sha256": file_hash(cand)}],
        input_hash=digest(t["request"]),
    )
    tasks.decide(t["id"], outcome="accept", actor="Wenyu", rationale="Accepted", action_hash=t["action_hash"], proof=_LOCAL_HUMAN)

    # Now add a schema-valid research_plan.json where ONLY question_blockers is non-empty
    # (blocking_unknowns=[], blocked_conditions=[], blocking_reasons=[]).
    plan = _valid_research_plan()
    plan["question_plans"][0]["blockers"] = ["Awaiting downstream gauge metadata sign-off"]
    plan_path = ws.project_dir("p-plan") / "research_plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")

    report = assess_submission_readiness(ws, "p-plan")
    assert report["ok"] is True
    assert report["verdict"] == "not_ready"
    assert report["blocking_count"] >= 1
    by_id = {c["id"]: c for c in report["checks"]}
    gate_check = by_id["stage_gates.design_and_plan"]
    assert gate_check["status"] == "block"
    assert "question blocker" in gate_check["detail"]

    # Also test fallback when ready_for_execution_gate=False without explicit blocker lists
    import research_hub.workspace.readiness as readiness_mod

    orig_assess = __import__("research_hub.workspace.stage_gates", fromlist=["assess_project_gates"]).assess_project_gates
    monkeypatch.setattr(
        "research_hub.workspace.stage_gates.assess_project_gates",
        lambda w, pid, **kw: {
            **orig_assess(w, pid, **kw),
            "research_plan": {
                "exists": True,
                "valid": True,
                "ready_for_execution_gate": False,
                "blocking_reasons": [],
                "blocking_unknowns": [],
                "blocked_conditions": [],
                "question_blockers": [],
            },
        },
    )
    report_fallback = readiness_mod.assess_submission_readiness(ws, "p-plan")
    assert report_fallback["verdict"] == "not_ready"
    gate_fb = {c["id"]: c for c in report_fallback["checks"]}["stage_gates.design_and_plan"]
    assert gate_fb["status"] == "block"
    assert "Research plan execution gate is blocked." in gate_fb["detail"]


# ---------------------------------------------------------------------------
# P0.5: mcp_server.main(["--root", ...]) + _resolve_mcp_workspace_root
# ---------------------------------------------------------------------------


def test_p0_5_mcp_main_root_cli_and_programmatic_kwargs(tmp_path: Path, monkeypatch):
    ws1 = Workspace(tmp_path / "ws1")
    ws1.create_project(id="proj-one", title="Workspace One", archetype="empirical")
    ws2 = Workspace(tmp_path / "ws2")
    ws2.create_project(id="proj-two", title="Workspace Two", archetype="review")

    run_calls: list[dict] = []
    monkeypatch.setattr(mcp_server_mod.mcp, "run", lambda **kwargs: run_calls.append(kwargs))

    mcp_server_mod.main([str("--root"), str(ws1.root), "--transport", "stdio"])
    assert run_calls == [{"transport": "stdio"}]
    assert os.environ["RESEARCH_HUB_WORKSPACE_ROOT"] == str(ws1.root)
    assert mcp_server_mod._resolve_mcp_workspace_root("") == str(ws1.root)
    assert mcp_server_mod._resolve_mcp_workspace_root(str(ws2.root)) == str(ws2.root)

    # Calling workspace_inspect and workspace_project with empty root resolves to ws1.root
    listed = mcp_server_mod.workspace_inspect(root="", operation="list")
    assert listed["ok"] is True
    assert [p["id"] for p in listed["projects"]] == ["proj-one"]

    snap = mcp_server_mod.workspace_project(
        root="",
        operation="show",
        data={"project_id": "proj-one"},
    )
    assert snap["ok"] is True
    assert snap["project"]["id"] == "proj-one"

    # Explicit root overrides RESEARCH_HUB_WORKSPACE_ROOT
    listed_ws2 = mcp_server_mod.workspace_inspect(root=str(ws2.root), operation="list")
    assert listed_ws2["ok"] is True
    assert [p["id"] for p in listed_ws2["projects"]] == ["proj-two"]

    # Programmatic kwargs invocation (argv=None, not research-hub-mcp) still works cleanly
    run_calls.clear()
    mcp_server_mod.main(transport="streamable-http", host="127.0.0.1", port=8899)
    assert run_calls == [{"transport": "streamable-http", "host": "127.0.0.1", "port": 8899}]


def test_p1_mcp_main_rejects_invalid_root_and_resolve_fails_closed(tmp_path: Path, monkeypatch, capsys):
    run_calls: list[dict] = []
    monkeypatch.setattr(mcp_server_mod.mcp, "run", lambda **kwargs: run_calls.append(kwargs))
    monkeypatch.delenv("RESEARCH_HUB_WORKSPACE_ROOT", raising=False)

    # 1. Empty root fail-closed when RESEARCH_HUB_WORKSPACE_ROOT is unset/whitespace
    empty_cwd = tmp_path / "empty_cwd"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)
    with pytest.raises(WorkspaceError) as exc_empty:
        mcp_server_mod._resolve_mcp_workspace_root("")
    assert exc_empty.value.code == "invalid_request"

    monkeypatch.setenv("RESEARCH_HUB_WORKSPACE_ROOT", "   ")
    with pytest.raises(WorkspaceError) as exc_ws_env:
        mcp_server_mod._resolve_mcp_workspace_root("  ")
    assert exc_ws_env.value.code == "invalid_request"
    monkeypatch.delenv("RESEARCH_HUB_WORKSPACE_ROOT", raising=False)

    inspect_res = mcp_server_mod.workspace_inspect(root="", operation="list")
    assert inspect_res["ok"] is False
    assert inspect_res["code"] == "invalid_request"
    proj_res = mcp_server_mod.workspace_project(root="", operation="list")
    assert proj_res["ok"] is False
    assert proj_res["code"] == "invalid_request"
    assert not (empty_cwd / ".research").exists()

    # 2. main(--root ...) rejects non-existent dir, regular file, whitespace, and symlink/reparse
    missing_dir = tmp_path / "typo-nonexistent-ws"
    with pytest.raises(SystemExit) as exc_missing:
        mcp_server_mod.main(["--root", str(missing_dir), "--transport", "stdio"])
    assert exc_missing.value.code == 2
    assert "existing directory" in capsys.readouterr().err
    assert "RESEARCH_HUB_WORKSPACE_ROOT" not in os.environ
    assert not missing_dir.exists()

    file_target = tmp_path / "not_a_dir.txt"
    file_target.write_text("file", encoding="utf-8")
    with pytest.raises(SystemExit) as exc_file:
        mcp_server_mod.main(["--root", str(file_target), "--transport", "stdio"])
    assert exc_file.value.code == 2
    assert "existing directory" in capsys.readouterr().err
    assert "RESEARCH_HUB_WORKSPACE_ROOT" not in os.environ

    with pytest.raises(SystemExit) as exc_blank:
        mcp_server_mod.main(["--root", "   ", "--transport", "stdio"])
    assert exc_blank.value.code == 2
    assert "--root" in capsys.readouterr().err
    assert "RESEARCH_HUB_WORKSPACE_ROOT" not in os.environ

    linked_dir = tmp_path / "linked_ws"
    linked_dir.mkdir()
    orig_is_linked_node = run_prov_mod._is_linked_node
    monkeypatch.setattr(
        run_prov_mod,
        "_is_linked_node",
        lambda node: True if Path(node).name == "linked_ws" else orig_is_linked_node(node),
    )
    with pytest.raises(SystemExit) as exc_link:
        mcp_server_mod.main(["--root", str(linked_dir), "--transport", "stdio"])
    assert exc_link.value.code == 2
    assert "symlink or reparse point" in capsys.readouterr().err
    assert "RESEARCH_HUB_WORKSPACE_ROOT" not in os.environ
    assert run_calls == []


# ---------------------------------------------------------------------------
# P1-QW1: WritingAdapter always verifies SHA-256 + verify_file() before execution
# ---------------------------------------------------------------------------


def test_p1_qw1_writing_adapter_verifies_every_init_and_rejects_mtime_preserving_tamper(
    tmp_path: Path, monkeypatch
):
    bundle_dir = tmp_path / "bundle_v2"
    _build_inspecting_adapter(bundle_dir, skill_version="2.0.0")

    hash_calls: list[str] = []
    orig_file_hash = writing_mod.file_hash

    def _counting_hash(path: Path) -> str:
        hash_calls.append(Path(path).as_posix())
        return orig_file_hash(path)

    monkeypatch.setattr(writing_mod, "file_hash", _counting_hash)

    # 1. Every WritingAdapter(root) hashes all manifest files + adapter.json (no mtime/size bypass)
    adapter = WritingAdapter(bundle_dir)
    first_count = len(hash_calls)
    assert first_count > 0

    hash_calls.clear()
    WritingAdapter(bundle_dir)
    assert len(hash_calls) == first_count

    # 2. Equal-length + restored st_mtime_ns tampering is rejected at WritingAdapter(root)
    target_script = bundle_dir / PREFIX / "scripts" / SCRIPTS["state"]
    sibling_script = bundle_dir / PREFIX / "scripts" / SCRIPTS["consistency"]
    original_bytes = target_script.read_bytes()
    orig_stat = target_script.stat()
    assert b"PASS" in original_bytes
    tampered_bytes = original_bytes.replace(b"PASS", b"FAIL", 1)
    assert len(tampered_bytes) == len(original_bytes)
    target_script.write_bytes(tampered_bytes)
    os.utime(target_script, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))

    with pytest.raises(WorkspaceError) as exc_edit:
        WritingAdapter(bundle_dir)
    assert exc_edit.value.code == "adapter_changed"

    # Restore original bytes & mtime; construct a verified adapter, then tamper right before _run_verified_script
    target_script.write_bytes(original_bytes)
    os.utime(target_script, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    verified = WritingAdapter(bundle_dir)

    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-sec", title="Sec Check", archetype="empirical")

    subproc_calls: list[list[str]] = []
    orig_subproc_run = writing_mod.subprocess.run

    def _spy_run(*args, **kwargs):
        subproc_calls.append(list(args[0]))
        return orig_subproc_run(*args, **kwargs)

    monkeypatch.setattr(writing_mod.subprocess, "run", _spy_run)

    # Tamper target script with equal length + restored mtime_ns after init
    target_script.write_bytes(tampered_bytes)
    os.utime(target_script, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    with pytest.raises(WorkspaceError) as exc_run:
        verified._run_verified_script(verified, ws, SCRIPTS["state"], ["--help"], label="State check")
    assert exc_run.value.code == "adapter_changed"
    assert subproc_calls == []

    # Restore target script, tamper sibling script with equal length + restored mtime_ns
    target_script.write_bytes(original_bytes)
    os.utime(target_script, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    sib_bytes = sibling_script.read_bytes()
    sib_stat = sibling_script.stat()
    sib_tampered = sib_bytes.replace(b"PASS", b"FAIL", 1)
    assert len(sib_tampered) == len(sib_bytes)
    sibling_script.write_bytes(sib_tampered)
    os.utime(sibling_script, ns=(sib_stat.st_atime_ns, sib_stat.st_mtime_ns))
    with pytest.raises(WorkspaceError) as exc_sib:
        verified._run_verified_script(verified, ws, SCRIPTS["state"], ["--help"], label="State check")
    assert exc_sib.value.code == "adapter_changed"
    assert subproc_calls == []
    sibling_script.write_bytes(sib_bytes)
    os.utime(sibling_script, ns=(sib_stat.st_atime_ns, sib_stat.st_mtime_ns))

    # 3. Adding an unverified .py file in scripts/ fails closed -> adapter_invalid (both init and _run_verified_script)
    rogue_script = bundle_dir / PREFIX / "scripts" / "rogue_unverified.py"
    rogue_script.write_text("print('rogue')\n", encoding="utf-8")
    with pytest.raises(WorkspaceError) as exc_add:
        WritingAdapter(bundle_dir)
    assert exc_add.value.code == "adapter_invalid"
    with pytest.raises(WorkspaceError) as exc_add_run:
        verified._run_verified_script(verified, ws, SCRIPTS["state"], ["--help"], label="State check")
    assert exc_add_run.value.code == "adapter_invalid"

    rogue_script.unlink()
    # 4. Deleting a verified script fails closed -> missing_file
    target_script.unlink()
    with pytest.raises(WorkspaceError) as exc_del:
        WritingAdapter(bundle_dir)
    assert exc_del.value.code == "missing_file"
    assert adapter.template_path


def test_p1_qw1_discover_local_writing_adapter_skips_hashing_older_versions(tmp_path: Path, monkeypatch):
    cache_root = tmp_path / "cache"
    v180 = cache_root / "1.8.0"
    v205 = cache_root / "2.0.5"
    _build_inspecting_adapter(v180, skill_version="1.8.0")
    _build_inspecting_adapter(v205, skill_version="2.0.5")

    hashed_paths: list[str] = []
    orig_file_hash = writing_mod.file_hash

    def _spy_hash(path: Path) -> str:
        hashed_paths.append(Path(path).resolve().as_posix())
        return orig_file_hash(path)

    monkeypatch.setattr(writing_mod, "file_hash", _spy_hash)

    found = discover_local_writing_adapter([cache_root])
    assert found is not None
    found_path, adapter = found
    assert found_path == v205.resolve()
    assert adapter.sha256
    assert any(v205.resolve().as_posix() in p for p in hashed_paths)
    assert not any(v180.resolve().as_posix() in p for p in hashed_paths)


# ---------------------------------------------------------------------------
# P1-QW4: Workspace.snapshot() calls records, artifacts, verify_run_receipts once
# ---------------------------------------------------------------------------


def test_p1_qw4_workspace_snapshot_calls_core_queries_once(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-snap", title="Snapshot Fanout", archetype="empirical")
    s1 = ws.add_record("p-snap", kind="source", data={"title": "Source 1", "locator": "https://doi.org/10.1000/s1", "doi": "10.1000/s1", "reading_scope": "full-text"})
    ws.add_record("p-snap", kind="screening", data={"source_id": s1["id"], "decision": "include", "rationale": "Relevant empirical study"})
    claim_rec = ws.add_record("p-snap", kind="claim", data={"text": "Claim 1", "source_ids": [s1["id"]]})

    art_file = ws.root / "notes.md"
    art_file.write_text("# Notes\nBody.\n", encoding="utf-8")
    art = ws.register_artifact("p-snap", path="notes.md", role="evidence", source_record_id=s1["id"])
    ws.add_dependency("p-snap", upstream_kind="artifact", upstream_id=art["id"], downstream_kind="claim", downstream_id=claim_rec["id"])

    in_file = ws.root / "data.csv"
    in_file.write_text("id,v\n1,2\n", encoding="utf-8")
    out_file = ws.root / "out.csv"
    out_file.write_text("r\n1\n", encoding="utf-8")
    record_run_receipt(
        ws.root,
        project_id="p-snap",
        run_id="run-snap-1",
        command_or_procedure="python run.py",
        archetype="empirical",
        primary_endpoint="r2",
        seed=42,
        n_repeats=3,
        inputs=[{"path": "data.csv", "split_role": "test", "entity_key": "id", "temporal_cutoff": "2025-01-01"}],
        controls={"control_role": "primary", "outcome_polarity": "supporting"},
        outputs=[{"path": "out.csv", "metric_summary": "R2=0.8"}],
    )

    counts = {"records_db": 0, "records": 0, "artifacts": 0, "verify_run_receipts": 0}
    orig_records_from_db = ws._records_from_db
    orig_records = ws.records
    orig_artifacts = ws.artifacts
    orig_verify = run_prov_mod.verify_run_receipts

    def _counted_records_from_db(db, project_id: str):
        counts["records_db"] += 1
        return orig_records_from_db(db, project_id)

    def _counted_records(project_id: str):
        counts["records"] += 1
        return orig_records(project_id)

    def _counted_artifacts(project_id: str, **kwargs):
        counts["artifacts"] += 1
        return orig_artifacts(project_id, **kwargs)

    def _counted_verify(*args, **kwargs):
        counts["verify_run_receipts"] += 1
        return orig_verify(*args, **kwargs)

    monkeypatch.setattr(ws, "_records_from_db", _counted_records_from_db)
    monkeypatch.setattr(ws, "records", _counted_records)
    monkeypatch.setattr(ws, "artifacts", _counted_artifacts)
    monkeypatch.setattr(run_prov_mod, "verify_run_receipts", _counted_verify)

    snap = ws.snapshot("p-snap")
    assert snap["ok"] is True
    assert counts["records_db"] + counts["records"] == 1
    assert counts["artifacts"] == 1
    assert counts["verify_run_receipts"] == 1


# ---------------------------------------------------------------------------
# P1-QW5: search records don't stale synthesis tasks; bootstrap 0-hit / 502 / summary == ""
# ---------------------------------------------------------------------------


def test_p1_qw5_search_record_does_not_stale_synthesis_and_bootstrap_contracts(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-boot", title="Bootstrap & Stale", archetype="review")
    ws.add_record("p-boot", kind="source", data={"title": "Existing Source", "locator": "https://doi.org/10.1000/exist", "doi": "10.1000/exist", "summary": "Keep"})

    tasks = TaskService(ws)
    synth_task = tasks.create("p-boot", operation="synthesize")
    tasks.check_inputs(synth_task)

    # Recording a kind="search" entry directly must NOT make synth_task stale
    from research_hub.workspace.core import encoded, now
    import uuid
    with ws.db(write=True) as db:
        db.execute(
            "INSERT INTO records VALUES (?,?,?,?)",
            (uuid.uuid4().hex, "p-boot", "search", encoded({"query": "drought", "provider": "openalex", "added_count": 0, "retrieved_at": now()})),
        )
    tasks.check_inputs(synth_task)
    handed_off = tasks.handoff(synth_task["id"])
    assert handed_off["ok"] is True
    assert handed_off["task"]["status"] == "awaiting_agent"

    # Bootstrap over WorkspaceServer: 0 results -> HTTP 200 ok=True, notice="no_results", still non-stale
    synth_task_2 = tasks.create("p-boot", operation="synthesize")
    search_mode = {"mode": "empty"}

    def _fake_search_backend(backend_name: str, query: str, limit: int):
        if search_mode["mode"] == "empty":
            return []
        if search_mode["mode"] == "error":
            raise RuntimeError(f"{backend_name} offline")
        if backend_name == "openalex":
            return [
                SearchResult(
                    title="Metadata Only Hydrological Paper",
                    doi="10.1000/meta-only",
                    year=2025,
                    venue="Journal of Hydrology",
                    authors=["Lee, Bo"],
                    abstract="",
                )
            ]
        return []

    monkeypatch.setattr(bootstrap_mod, "_search_backend", _fake_search_backend)

    server = WorkspaceServer(ws.root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        csrf = _fetch_csrf(base)
        url = f"{base}/api/v1/projects/p-boot/bootstrap"

        # 1. Zero hits -> HTTP 200, ok=True, notice="no_results"
        code_empty, res_empty = _post_json(url, {"query": "nonexistent niche topic"}, csrf=csrf, origin=base)
        assert code_empty == 200
        assert res_empty["ok"] is True
        assert res_empty["notice"] == "no_results"
        assert res_empty["added_count"] == 0
        # Audit search record emitted by bootstrap must NOT stale synth_task_2!
        tasks.check_inputs(synth_task_2)

        # 2. Provider exception -> HTTP 502, code="provider_unavailable"
        search_mode["mode"] = "error"
        code_err, res_err = _post_json(url, {"query": "hydrology"}, csrf=csrf, origin=base)
        assert code_err == 502
        assert res_err["ok"] is False
        assert res_err["code"] == "provider_unavailable"

        # 3. Metadata-only paper leaves summary == "" (no boilerplate synthesis)
        search_mode["mode"] = "metadata_only"
        code_meta, res_meta = _post_json(url, {"query": "hydrology metadata"}, csrf=csrf, origin=base)
        assert code_meta == 200
        assert res_meta["ok"] is True
        assert res_meta["added_count"] == 1
        added = res_meta["sources"][0]
        assert added["data"]["reading_scope"] == "metadata"
        assert added["data"]["summary"] == ""
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ---------------------------------------------------------------------------
# P1-QW6: Workspace.search_records (FTS5 + fallback) & cli_search._search ordering
# ---------------------------------------------------------------------------


def test_p1_qw6_search_records_fts5_and_fallback_and_cli_verify_order(tmp_path: Path, monkeypatch, capsys):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-fts", title="FTS Search", archetype="empirical")
    s1 = ws.add_record(
        "p-fts",
        kind="source",
        data={"title": "Watershed Reservoir Calibration", "locator": "https://doi.org/10.1000/fts1", "summary": "Coupled basin drought rules"},
    )
    s2 = ws.add_record(
        "p-fts",
        kind="source",
        data={"title": "Neural Surrogate Floodplain", "locator": "https://doi.org/10.1000/fts2", "summary": "Fast emulator"},
    )
    c1 = ws.add_record(
        "p-fts",
        kind="claim",
        data={"text": "Watershed calibration reduces peak error by 12%"},
    )

    # Empty / whitespace query returns []
    assert ws.search_records("p-fts", "   ") == []

    # FTS5 path matches both source and claim, and filters by kind & limit
    hits_all = ws.search_records("p-fts", "watershed")
    assert {r["id"] for r in hits_all} == {s1["id"], c1["id"]}
    assert s2["id"] not in {r["id"] for r in hits_all}

    hits_claim = ws.search_records("p-fts", "watershed", kind="claim")
    assert [r["id"] for r in hits_claim] == [c1["id"]]

    hits_limited = ws.search_records("p-fts", "watershed", limit=1)
    assert len(hits_limited) == 1

    # Drop records_fts table to force fallback scan path and verify identical accuracy
    with ws.db(write=True) as db:
        db.execute("DROP TRIGGER IF EXISTS records_fts_ai")
        db.execute("DROP TRIGGER IF EXISTS records_fts_ad")
        db.execute("DROP TRIGGER IF EXISTS records_fts_au")
        db.execute("DROP TABLE IF EXISTS records_fts")

    # Bypass _ensure_records_fts recreation in db() by patching _ensure_records_fts to no-op for fallback test
    monkeypatch.setattr(Workspace, "_ensure_records_fts", staticmethod(lambda _conn: None))
    fallback_hits = ws.search_records("p-fts", "watershed")
    assert {r["id"] for r in fallback_hits} == {s1["id"], c1["id"]}
    fallback_claim = ws.search_records("p-fts", "watershed", kind="claim")
    assert [r["id"] for r in fallback_claim] == [c1["id"]]

    # cli_search._search preserves input/output ordering under out-of-order concurrent verify_doi timings
    cfg_dir = tmp_path / "cfg_cli" / ".research_hub"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cli_search_mod, "get_config", lambda: SimpleNamespace(research_hub_dir=cfg_dir))
    monkeypatch.setattr(
        "research_hub.search.search_papers",
        lambda *args, **kwargs: [
            SearchResult(title="Paper-0", doi="10.1000/d0", year=2021, citation_count=10, source="openalex"),
            SearchResult(title="Paper-1", doi="10.1000/d1", year=2022, citation_count=20, source="openalex"),
            SearchResult(title="Paper-2", doi="10.1000/d2", year=2023, citation_count=30, source="openalex"),
            SearchResult(title="Paper-3", doi="10.1000/d3", year=2024, citation_count=40, source="openalex"),
        ],
    )

    delays = {
        "10.1000/d0": (0.06, True),
        "10.1000/d1": (0.04, False),
        "10.1000/d2": (0.02, "raise"),
        "10.1000/d3": (0.00, True),
    }

    def _delayed_verify(doi: str):
        delay, outcome = delays[doi]
        time.sleep(delay)
        if outcome == "raise":
            raise RuntimeError("transient crossref error")
        return SimpleNamespace(ok=bool(outcome), doi=doi)

    monkeypatch.setattr(cli_search_mod, "verify_doi", _delayed_verify)
    rc = cli_search_mod._search("hydrology", limit=4, verify=True)
    assert rc == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 4
    assert lines[0].startswith("Paper-0\t10.1000/d0\t") and lines[0].endswith("\tVERIFIED")
    assert lines[1].startswith("Paper-1\t10.1000/d1\t") and lines[1].endswith("\tUNVERIFIED")
    assert lines[2].startswith("Paper-2\t10.1000/d2\t") and lines[2].endswith("\tUNVERIFIED")
    assert lines[3].startswith("Paper-3\t10.1000/d3\t") and lines[3].endswith("\tVERIFIED")


# ---------------------------------------------------------------------------
# Round 2 Regressions: Export preservation, single-snapshot atomicity,
# NLM lookup error classification, and daemon abstract_recovery exit latency
# ---------------------------------------------------------------------------


def test_r2_export_preserves_human_edited_note_base_and_nlm_pack_while_refreshing_unedited(
    tmp_path: Path,
):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-pres", title="Preserve Exports", archetype="review")
    s1 = ws.add_record(
        "p-pres",
        kind="source",
        data={"title": "Edited Paper", "locator": "https://doi.org/10.1000/ed1", "doi": "10.1000/ed1", "summary": "Initial A"},
    )
    s2 = ws.add_record(
        "p-pres",
        kind="source",
        data={"title": "Fresh Paper", "locator": "https://doi.org/10.1000/fr2", "doi": "10.1000/fr2", "summary": "Initial B"},
    )

    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("{}", encoding="utf-8")
    hooks = sync_hooks_mod.WorkspaceSyncHooks(ws, integrations_mod.LocalIntegrationsManager(cfg))

    # 1. Obsidian: initial pack -> edit s1 note AND p-pres.base -> add curation to s2 -> re-pack
    obs1 = hooks.pack_obsidian("p-pres")
    assert obs1["preserved_files"] == []
    obs_dir = ws.root / obs1["export_dir"]
    s1_note = next(p for p in obs_dir.glob("*.md") if "edited-paper" in p.name)
    s2_note = next(p for p in obs_dir.glob("*.md") if "fresh-paper" in p.name)
    base_file = obs_dir / "p-pres.base"

    edited_s1_text = s1_note.read_text(encoding="utf-8") + "\n## Human Margin Note\nDo not clobber!\n"
    s1_note.write_text(edited_s1_text, encoding="utf-8")
    edited_base_text = base_file.read_text(encoding="utf-8") + "\n# custom-view-comment\n"
    base_file.write_text(edited_base_text, encoding="utf-8")

    # Update s2 via curation (and s1 too, so Hub wants to rewrite s1_note)
    ws.add_record("p-pres", kind="source_curation", data={"source_id": s1["id"], "summary": "Updated A"})
    ws.add_record("p-pres", kind="source_curation", data={"source_id": s2["id"], "summary": "Updated B"})

    obs2 = hooks.pack_obsidian("p-pres")
    assert s1_note.read_text(encoding="utf-8") == edited_s1_text
    assert base_file.read_text(encoding="utf-8") == edited_base_text
    assert "Updated B" in s2_note.read_text(encoding="utf-8")
    assert set(obs2["preserved_files"]) == {
        s1_note.relative_to(ws.root).as_posix(),
        base_file.relative_to(ws.root).as_posix(),
    }

    # Re-packing a third time STILL preserves human-edited files (even though excluded from manifest)
    obs3 = hooks.pack_obsidian("p-pres")
    assert s1_note.read_text(encoding="utf-8") == edited_s1_text
    assert base_file.read_text(encoding="utf-8") == edited_base_text
    assert set(obs3["preserved_files"]) == set(obs2["preserved_files"])

    # 2. NotebookLM bundle: initial bundle -> edit 00-notebooklm-source-pack.md -> curate s2 -> re-bundle
    nlm1 = hooks.bundle_notebooklm("p-pres")
    assert nlm1["preserved_files"] == []
    nlm_dir = ws.root / nlm1["export_dir"]
    pack_file = nlm_dir / "00-notebooklm-source-pack.md"
    s2_nlm_note = next(p for p in (nlm_dir / "sources").glob("*.md") if "fresh-paper" in p.name)
    edited_pack_text = pack_file.read_text(encoding="utf-8") + "\n## Custom NLM Synthesis Prompt\nKeep!\n"
    pack_file.write_text(edited_pack_text, encoding="utf-8")

    ws.add_record("p-pres", kind="source_curation", data={"source_id": s2["id"], "summary": "Updated B2"})
    nlm2 = hooks.bundle_notebooklm("p-pres")
    assert pack_file.read_text(encoding="utf-8") == edited_pack_text
    assert "Updated B2" in s2_nlm_note.read_text(encoding="utf-8")
    assert nlm2["preserved_files"] == [pack_file.relative_to(ws.root).as_posix()]


def test_r2_upload_notebooklm_single_snapshot_atomicity_and_nlm_lookup_error(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-snap-up", title="Snapshot Upload", archetype="review")
    s1 = ws.add_record("p-snap-up", kind="source", data={"title": "Snap One", "locator": "https://doi.org/10.1000/sn1", "doi": "10.1000/sn1", "summary": "S1"})

    kb_root = tmp_path / "kb"
    nlm_dir = kb_root / ".research_hub" / "nlm_sessions"
    nlm_dir.mkdir(parents=True, exist_ok=True)
    (nlm_dir / "state.json").write_text('{"cookies": [{"name": "SID", "value": "demo"}]}', encoding="utf-8")
    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"knowledge_base": {"root": str(kb_root)}}), encoding="utf-8")

    monkeypatch.setattr(nlm_auth_mod, "ensure_session_health", lambda sf: {"ok": True})

    list_mode = {"value": "ok"}

    class _FakeClient:
        def __init__(self, sf, headless=True, timeout_sec=120):
            pass

        def resolve_project_notebook(self, title: str, locked_notebook_id: str = ""):
            return SimpleNamespace(
                notebook_id="nb-snap",
                name=title,
                url="https://notebooklm.google.com/notebook/nb-snap",
            )

        def list_sources(self, notebook_id: str):
            if list_mode["value"] == "timeout":
                raise nlm_client_mod.NotebookLMError("upstream timeout")
            if list_mode["value"] == "auth":
                raise nlm_client_mod.NotebookLMError("Session expired; please login")
            return []

        def upload_source(self, notebook_id: str, *, text: str, title: str):
            return SimpleNamespace(ok=True, source_id="nlm-src-1", error="")

        def close(self):
            pass

    monkeypatch.setattr(nlm_client_mod, "NotebookLMClient", _FakeClient)

    rev = ws.project_revision("p-snap-up")

    # Verify upload_notebooklm opens db() once via snapshot and never reloads via ws.records/ws.artifacts
    db_calls = {"count": 0}
    orig_db = ws.db

    def _counting_db(*args, **kwargs):
        db_calls["count"] += 1
        return orig_db(*args, **kwargs)

    monkeypatch.setattr(ws, "db", _counting_db)
    monkeypatch.setattr(ws, "records", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not reload records")))
    monkeypatch.setattr(ws, "artifacts", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not reload artifacts")))

    hooks = sync_hooks_mod.WorkspaceSyncHooks(ws, integrations_mod.LocalIntegrationsManager(cfg))

    res = hooks.upload_notebooklm(
        "p-snap-up",
        {"selected_source_ids": [s1["id"]], "expected_revision": rev, "expected_source_ids": [s1["id"]]},
    )
    assert res["ok"] is True
    assert res["preserved_files"] == []
    # 1 db() from _validate_project_id pre-lock check + 1 single read-transaction snapshot;
    # _bundle_notebooklm_locked uses preloaded snapshot with 0 additional SQLite reads.
    assert db_calls["count"] == 2
    snapshot = hooks._snapshot_project_sources_for_upload("p-snap-up", [s1["id"]], expected_revision=rev)
    db_calls["count"] = 0
    hooks._bundle_notebooklm_locked("p-snap-up", [s1["id"]], preloaded=snapshot)
    assert db_calls["count"] == 0

    # Concurrent mutation changes revision -> HTTP 409 revision_conflict
    monkeypatch.setattr(ws, "db", orig_db)
    ws.add_record("p-snap-up", kind="source", data={"title": "Concurrent Two", "locator": "https://doi.org/10.1000/sn2"})

    server = WorkspaceServer(ws.root, port=0, integrations_config=cfg)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        csrf = _fetch_csrf(base)
        url = f"{base}/api/v1/projects/p-snap-up/integrations/notebooklm/upload"

        code_409, body_409 = _post_json(
            url,
            {"selected_source_ids": [s1["id"]], "expected_revision": rev},
            csrf=csrf,
            origin=base,
        )
        assert code_409 == 409
        assert body_409["code"] == "revision_conflict"

        # Non-auth NotebookLMError in list_sources -> HTTP 502 nlm_lookup_failed
        cur_rev = ws.project_revision("p-snap-up")
        list_mode["value"] = "timeout"
        code_502, body_502 = _post_json(
            url,
            {"selected_source_ids": [s1["id"]], "expected_revision": cur_rev},
            csrf=csrf,
            origin=base,
        )
        assert code_502 == 502
        assert body_502["code"] == "nlm_lookup_failed"

        # Auth NotebookLMError in list_sources -> HTTP 400 nlm_auth_expired
        list_mode["value"] = "auth"
        code_400, body_400 = _post_json(
            url,
            {"selected_source_ids": [s1["id"]], "expected_revision": cur_rev},
            csrf=csrf,
            origin=base,
        )
        assert code_400 == 400
        assert body_400["code"] == "nlm_auth_expired"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_r2_recover_abstract_daemon_threads_do_not_block_subprocess_exit():
    import subprocess
    import sys

    script = (
        "import sys, time\n"
        "import research_hub.search.abstract_recovery as ar\n"
        "def fast(doi, timeout=10):\n"
        "    time.sleep(0.02)\n"
        "    return ar.RecoveredAbstract(text='This watershed modeling study evaluates multi-agent calibration accuracy across fifty river basins.', source='crossref')\n"
        "def slow(doi, timeout=10):\n"
        "    time.sleep(2.0)\n"
        "    return ar.RecoveredAbstract(text='', source='')\n"
        "ar._recover_from_crossref = fast\n"
        "ar._recover_from_unpaywall = slow\n"
        "ar._recover_from_openalex = slow\n"
        "ar._recover_from_semantic_scholar = slow\n"
        "sys.stdout.write('READY\\n')\n"
        "sys.stdout.flush()\n"
        "res = ar.recover_abstract('10.1000/daemon-exit', timeout=5)\n"
        "assert res.source == 'crossref'\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready_line = proc.stdout.readline()
        assert ready_line.strip() == "READY"
        started = time.monotonic()
        returncode = proc.wait(timeout=5)
        elapsed = time.monotonic() - started
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()
    assert returncode == 0
    assert elapsed < 0.8
