"""Tests for One-Shot Onboarding (writing auto-discovery, topic bootstrap, cross-host MCP)."""

from __future__ import annotations

import json
from pathlib import Path
import threading

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]

from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from research_hub.cli import _install_mcp, build_parser, main as cli_main
from research_hub.cli_maintenance import _get_mcp_config_path
from research_hub.mcp_server import workspace_project
from research_hub.search.base import SearchResult
from research_hub.setup_command import detect_host
from research_hub.skill_installer import PLATFORMS
from research_hub.workspace.bootstrap import bootstrap_project_topic
from research_hub.workspace.core import Workspace, WorkspaceError
from research_hub.workspace.server import WorkspaceServer
from research_hub.workspace.writing import (
    WritingAdapter,
    discover_local_writing_adapter,
    ensure_writing_adapter_env,
)
from tests.test_workspace_writing_v180 import _build_v180_fixture_bundle


# ---------------------------------------------------------------------------
# 1. Verified Writing Adapter Auto-Discovery
# ---------------------------------------------------------------------------


def test_discover_local_writing_adapter_picks_newest_valid_bundle(tmp_path):
    cache_root = tmp_path / "cache"
    v180 = cache_root / "1.8.0"
    v201 = cache_root / "2.0.1"
    tampered_202 = cache_root / "2.0.2"
    _build_v180_fixture_bundle(v180)
    _build_v180_fixture_bundle(v201)
    _build_v180_fixture_bundle(tampered_202)
    # Tamper a verified file in 2.0.2 -> must be rejected and fall back to 2.0.1
    (tampered_202 / "skills/academic-writing-skills/scripts/audit_manuscript_state.py").write_text(
        "# tampered\n", encoding="utf-8"
    )

    found = discover_local_writing_adapter([cache_root])
    assert found is not None
    found_path, adapter = found
    assert found_path == v201.resolve()
    assert adapter.sha256


def test_ensure_writing_adapter_env_respects_override_and_opt_out(tmp_path, monkeypatch):
    cache_root = tmp_path / "cache"
    v201 = cache_root / "2.0.1"
    _build_v180_fixture_bundle(v201)

    # Anchor monkeypatch before direct os.environ mutation by ensure_writing_adapter_env
    monkeypatch.setenv("RESEARCH_HUB_WRITING_ADAPTER", "")
    monkeypatch.delenv("RESEARCH_HUB_WRITING_ADAPTER", raising=False)
    # Fail-closed baseline before ensure runs
    with pytest.raises(WorkspaceError, match="RESEARCH_HUB_WRITING_ADAPTER"):
        WritingAdapter()

    discovered = ensure_writing_adapter_env([cache_root])
    assert discovered is not None
    assert Path(discovered["path"]) == v201.resolve()
    assert WritingAdapter().root == v201.resolve()

    # Opt-out prevents auto-population
    monkeypatch.setenv("RESEARCH_HUB_WRITING_ADAPTER", "off")
    assert ensure_writing_adapter_env([cache_root]) is None

    # Explicit user path is preserved untouched
    monkeypatch.setenv("RESEARCH_HUB_WRITING_ADAPTER", str(tmp_path / "custom"))
    assert ensure_writing_adapter_env([cache_root]) is None


# ---------------------------------------------------------------------------
# 2. One-Shot Topic Bootstrap (Backend, Dedup, Fallback, REST & MCP)
# ---------------------------------------------------------------------------


def test_bootstrap_project_topic_ingests_dedups_and_falls_back(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    ws.create_project(id="water-chns", title="CHNS Water Governance", archetype="empirical")

    long_abstract = "Word " * 200  # 1,000 chars: must NOT be truncated to 600 chars
    sample_hits = [
        SearchResult(
            title="Complexity of Coupled Human and Natural Systems",
            doi="https://doi.org/10.1126/science.1144004",
            year=2007,
            venue="Science",
            authors=["Jianguo Liu", "Elinor Ostrom"],
            abstract=long_abstract.strip(),
        ),
        SearchResult(
            title="Socio-hydrology: A new science of people and water",
            doi="10.1002/hyp.8426",
            year=2012,
            venue="Hydrological Processes",
            authors=["Murugesu Sivapalan"],
            abstract="",
        ),
    ]

    class FakeOpenAlex:
        def __init__(self, **_kwargs):
            pass

        def search(self, query, limit=8):
            return sample_hits

    monkeypatch.setattr("research_hub.search.openalex.OpenAlexBackend", FakeOpenAlex)
    res1 = bootstrap_project_topic(ws, "water-chns", query="coupled human natural systems", limit=8)
    assert res1["ok"] is True
    assert res1["provider"] == "openalex"
    assert res1["added_count"] == 2
    assert res1["skipped_duplicates"] == 0
    assert res1["untrusted_content_hint"] is True

    records = [r for r in ws.records("water-chns") if r["kind"] == "source"]
    by_doi = {r["data"]["doi"]: r["data"] for r in records}
    assert by_doi["10.1126/science.1144004"]["reading_scope"] == "abstract"
    assert by_doi["10.1126/science.1144004"]["summary"] == long_abstract.strip()
    assert by_doi["10.1126/science.1144004"]["identity_status"] == "unverified"
    assert by_doi["10.1002/hyp.8426"]["reading_scope"] == "metadata"
    curations = [r for r in ws.records("water-chns") if r["kind"] == "source_curation"]
    assert len(curations) == 2

    # Repeat run must deduplicate cleanly; also exercise Crossref fallback when OpenAlex fails
    class BrokenOpenAlex:
        def __init__(self, **_kwargs):
            pass

        def search(self, query, limit=8):
            raise RuntimeError("network blip")

    class FakeCrossref:
        def __init__(self, **_kwargs):
            pass

        def search(self, query, limit=8):
            return [
                sample_hits[0],  # duplicate DOI -> skipped
                SearchResult(
                    title="Socio-hydrology: conceptualising human-flood interactions",
                    doi="10.5194/hess-17-3295-2013",
                    year=2013,
                    venue="Hydrology and Earth System Sciences",
                    authors=["Giuliano Di Baldassarre"],
                    abstract="Levee effect dynamic human-flood model.",
                ),
            ]

    monkeypatch.setattr("research_hub.search.openalex.OpenAlexBackend", BrokenOpenAlex)
    monkeypatch.setattr("research_hub.search.crossref.CrossrefBackend", FakeCrossref)
    res2 = bootstrap_project_topic(ws, "water-chns", query="human-flood dynamics", limit=8)
    assert res2["ok"] is True
    assert res2["provider"] == "crossref"
    assert res2["added_count"] == 1
    assert res2["skipped_duplicates"] == 1

    # Both providers fail -> graceful provider_unavailable error
    class EmptyCrossref:
        def __init__(self, **_kwargs):
            pass

        def search(self, query, limit=8):
            return []

    monkeypatch.setattr("research_hub.search.crossref.CrossrefBackend", EmptyCrossref)
    res3 = bootstrap_project_topic(ws, "water-chns", query="zero hits", limit=4)
    assert res3["ok"] is False
    assert res3["code"] == "provider_unavailable"


def test_bootstrap_via_rest_and_mcp(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    ws.create_project(id="p1", title="P1", archetype="empirical")

    class FakeOpenAlex:
        def __init__(self, **_kwargs):
            pass

        def search(self, query, limit=8):
            return [
                SearchResult(
                    title="Test Hydro Paper",
                    doi="10.1000/hydro-1",
                    year=2024,
                    venue="Journal of Hydrology",
                    abstract="Verified abstract.",
                )
            ]

    monkeypatch.setattr("research_hub.search.openalex.OpenAlexBackend", FakeOpenAlex)

    # MCP call
    mcp_res = workspace_project(
        str(tmp_path),
        "bootstrap",
        {"project_id": "p1", "query": "hydrology", "limit": 4},
    )
    assert mcp_res["ok"] is True and mcp_res["added_count"] == 1

    # Loopback REST endpoint
    srv = WorkspaceServer(tmp_path, port=0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        req = Request(
            f"http://127.0.0.1:{srv.server_port}/api/v1/projects/p1/bootstrap",
            data=json.dumps({"query": "hydrology", "limit": 4}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": srv.csrf},
            method="POST",
        )
        with urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["ok"] is True
        assert payload["skipped_duplicates"] == 1
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


# ---------------------------------------------------------------------------
# 3. Cross-Host One-Shot MCP Installer & Antigravity Support
# ---------------------------------------------------------------------------


def test_antigravity_platform_and_host_detection(monkeypatch):
    assert "antigravity" in PLATFORMS
    monkeypatch.setenv("ANTIGRAVITY_SESSION", "1")
    monkeypatch.delenv("RH_HOST", raising=False)
    for key in ("CLAUDE_CODE_SESSION", "CLAUDE_PROJECT_DIR", "CURSOR_SESSION", "CODEX_CLI_SESSION", "GEMINI_CLI_SESSION"):
        monkeypatch.delenv(key, raising=False)
    assert detect_host() == "antigravity"


def test_cross_host_mcp_config_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    assert _get_mcp_config_path("claude-code") == (tmp_path / ".claude.json", "json")
    assert _get_mcp_config_path("cursor") == (tmp_path / ".cursor" / "mcp.json", "json")
    assert _get_mcp_config_path("antigravity") == (tmp_path / ".gemini" / "antigravity" / "mcp_config.json", "json")
    assert _get_mcp_config_path("codex") == (tmp_path / ".codex" / "config.toml", "toml")


def test_codex_mcp_profile_and_explicit_target(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    profile = tmp_path / "research profile"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CODEX_HOME", str(profile))
    args = ["install", "--mcp", "--platform", "codex"]
    config = profile / "config.toml"
    assert cli_main([*args, "--dry-run"]) == 0
    assert str(config) in capsys.readouterr().out
    assert not profile.exists()

    explicit = tmp_path / "explicit.toml"
    assert cli_main([*args, "--mcp-target", str(explicit)]) == 0
    assert "research-hub" in tomllib.loads(explicit.read_text(encoding="utf-8"))["mcp_servers"]
    assert not config.exists()
    assert cli_main(args) == 0
    assert "research-hub" in tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]
    assert not (home / ".codex").exists()


def test_install_mcp_dry_run_codex_toml_and_fail_closed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("CODEX_HOME", "")

    # Dry-run writes nothing
    args = build_parser().parse_args(["install", "--mcp", "--platform", "antigravity", "--dry-run"])
    assert args.dry_run is True and args.platform == "antigravity"
    rc = cli_main(["install", "--mcp", "--platform", "antigravity", "--dry-run"])
    assert rc == 0
    assert not (tmp_path / ".gemini" / "antigravity" / "mcp_config.json").exists()

    # Actual write for antigravity
    rc2 = cli_main(["install", "--mcp", "--platform", "antigravity"])
    assert rc2 == 0
    ag_cfg = json.loads((tmp_path / ".gemini" / "antigravity" / "mcp_config.json").read_text(encoding="utf-8"))
    assert ag_cfg["mcpServers"]["research-hub"] == {"command": "research-hub", "args": ["serve"]}

    # Codex TOML write + idempotent re-run
    codex_cfg = tmp_path / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True)
    codex_cfg.write_text('model = "gpt-5"\n', encoding="utf-8")
    assert cli_main(["install", "--mcp", "--platform", "codex"]) == 0
    parsed = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
    assert parsed["model"] == "gpt-5"
    assert parsed["mcp_servers"]["research-hub"] == {"command": "research-hub", "args": ["serve"]}
    # Idempotent re-run
    before = codex_cfg.read_text(encoding="utf-8")
    assert cli_main(["install", "--mcp", "--platform", "codex"]) == 0
    assert codex_cfg.read_text(encoding="utf-8") == before

    # Fail-closed on corrupt JSON / TOML without overwriting
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    assert _install_mcp(bad_json, platform="cursor") == 1
    assert bad_json.read_text(encoding="utf-8") == "{not valid json"

    bad_toml = tmp_path / "bad.toml"
    bad_toml.write_text("[broken", encoding="utf-8")
    assert _install_mcp(bad_toml, platform="codex") == 1
    assert bad_toml.read_text(encoding="utf-8") == "[broken"

    # Malformed mcpServers type fails closed without overwrite
    bad_servers = tmp_path / "bad_servers.json"
    bad_servers.write_text('{"mcpServers": "not-a-dict"}', encoding="utf-8")
    assert _install_mcp(bad_servers, platform="claude-code") == 1
    assert bad_servers.read_text(encoding="utf-8") == '{"mcpServers": "not-a-dict"}'


def test_install_skill_dry_run_and_mcp_target_guard(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setitem(
        PLATFORMS,
        "claude-code",
        type(PLATFORMS["claude-code"])(name="Claude Code", skills_root=tmp_path / ".claude" / "skills"),
    )
    rc = cli_main(["install", "--platform", "claude-code", "--dry-run"])
    assert rc == 0
    assert "[dry-run] Would install" in capsys.readouterr().out
    assert not (tmp_path / ".claude" / "skills").exists()

    rc_bad = cli_main(["install", "--platform", "claude-code", "--mcp-target", str(tmp_path / "x.json")])
    assert rc_bad == 1


def test_bootstrap_invalid_query_and_limit_rejected_over_rest(tmp_path):
    ws = Workspace(tmp_path)
    ws.create_project(id="p1", title="P1", archetype="empirical")
    srv = WorkspaceServer(tmp_path, port=0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        for bad_body in (
            {"query": "", "limit": 5},
            {"query": "x" * 501, "limit": 5},
            {"query": "water", "limit": 0},
            {"query": "water", "limit": 16},
            {"query": "water", "limit": True},
        ):
            req = Request(
                f"http://127.0.0.1:{srv.server_port}/api/v1/projects/p1/bootstrap",
                data=json.dumps(bad_body).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": srv.csrf},
                method="POST",
            )
            with pytest.raises(HTTPError) as exc_info:
                urlopen(req, timeout=10)
            assert exc_info.value.code == 400
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)


def test_discover_local_writing_adapter_skips_reparse_or_symlink(tmp_path, monkeypatch):
    from research_hub.workspace import writing as writing_mod

    cache_root = tmp_path / "cache"
    v201 = cache_root / "2.0.1"
    v180 = cache_root / "1.8.0"
    _build_v180_fixture_bundle(v180)
    _build_v180_fixture_bundle(v201)

    real_check = writing_mod._is_reparse_or_symlink
    monkeypatch.setattr(
        writing_mod,
        "_is_reparse_or_symlink",
        lambda path: True if path == v201 else real_check(path),
    )
    found = discover_local_writing_adapter([cache_root])
    assert found is not None
    assert found[0] == v180.resolve()


def test_discover_local_writing_adapter_handles_permission_error_and_cross_root_semver(tmp_path, monkeypatch):
    root_bad = tmp_path / "unreadable"
    root_pre = tmp_path / "root_pre"
    root_stable = tmp_path / "root_stable"
    root_bad.mkdir()
    v_pre = root_pre / "2.0.1-rc.1"
    v_stable = root_stable / "2.0.1"
    _build_v180_fixture_bundle(v_pre)
    _build_v180_fixture_bundle(v_stable)

    orig_exists = Path.exists

    def gated_exists(self):
        if self == root_bad:
            raise PermissionError("Access denied")
        return orig_exists(self)

    monkeypatch.setattr(Path, "exists", gated_exists)
    found = discover_local_writing_adapter([root_bad, root_pre, root_stable])
    assert found is not None
    assert found[0] == v_stable.resolve()


def test_bootstrap_project_topic_concurrent_threads_deduplicate(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    ws.create_project(id="concurrent-p", title="Concurrent Water", archetype="empirical")

    sample_hits = [
        SearchResult(
            title="Shared Watershed Study",
            doi="10.1000/shared-1",
            year=2023,
            venue="Water Resources Research",
            authors=["A. Author"],
            abstract="Shared watershed abstract.",
        ),
        SearchResult(
            title="Basin Tradeoff Analysis",
            doi="10.1000/shared-2",
            year=2024,
            venue="Journal of Hydrology",
            authors=["B. Author"],
            abstract="Basin tradeoff abstract.",
        ),
    ]

    class FakeOpenAlex:
        def __init__(self, **_kwargs):
            pass

        def search(self, query, limit=8):
            return list(sample_hits)

    monkeypatch.setattr("research_hub.search.openalex.OpenAlexBackend", FakeOpenAlex)

    results: list[dict] = []
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def worker():
        try:
            barrier.wait(timeout=5)
            results.append(bootstrap_project_topic(ws, "concurrent-p", query="watershed", limit=8))
        except Exception as exc:  # pragma: no cover - assertion checks empty
            errors.append(exc)

    threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=10)

    assert not errors
    assert len(results) == 2
    assert sum(r["added_count"] for r in results) == 2
    sources = [r for r in ws.records("concurrent-p") if r["kind"] == "source"]
    assert len(sources) == 2
