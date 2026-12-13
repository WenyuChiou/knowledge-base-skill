"""Comprehensive backend regression tests for PR B (7 backend improvements)."""

from __future__ import annotations

import builtins
import io
import json
import os
from pathlib import Path
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

import pytest

import research_hub.cli as legacy_cli_mod
import research_hub.cli_entry as cli_entry_mod
import research_hub.search.crossref as crossref_mod
import research_hub.workspace.bootstrap as bootstrap_mod
import research_hub.workspace.cli as workspace_cli_mod
import research_hub.workspace.integrations as integrations_mod
import research_hub.workspace.library_snapshot as library_snapshot_mod
import research_hub.workspace.sync_hooks as sync_hooks_mod
from research_hub.search.base import SearchResult
from research_hub.workspace.actions import ActionService
from research_hub.workspace.core import Workspace, WorkspaceError, digest, file_hash, resolve_reading_scope
from research_hub.workspace.server import WorkspaceServer
from research_hub.workspace.service import WorkspaceService
from research_hub.workspace.tasks import TaskService, _LOCAL_HUMAN


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch):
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
        "RESEARCH_HUB_WRITING_ADAPTER",
        "RESEARCH_HUB_AGENT_POLICY",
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


def _get_json(url: str, *, headers: dict[str, str] | None = None) -> tuple[int, dict]:
    req = Request(url, headers=headers or {}, method="GET")
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_json(
    url: str,
    payload: dict,
    *,
    csrf: str | None = None,
    origin: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if csrf is not None:
        headers["X-CSRF-Token"] = csrf
    if origin is not None:
        headers["Origin"] = origin
    if extra_headers:
        headers.update(extra_headers)
    req = Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# 1. Crossref search rich metadata & limit up to 25 (default 10)
# ---------------------------------------------------------------------------


def test_crossref_search_rich_metadata_and_limit_bounds(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-search", title="Search Metadata")

    seen_limits: list[int] = []

    def _fake_search(self, query: str, *, limit: int = 20, **_kwargs):
        seen_limits.append(limit)
        return [
            SearchResult(
                title="Hydrological Surrogates",
                doi="10.1000/hydro1",
                authors=["Alice Chen", "Bob Smith"],
                year=2025,
                venue="Journal of Hydrology",
                abstract="We evaluate surrogate accuracy across 50 basins.",
                url="https://doi.org/10.1000/hydro1",
            ),
            SearchResult(
                title="Metadata Only Note",
                doi="10.1000/meta2",
                authors=["Carol Lee"],
                year=2024,
                venue="Water Resources Research",
                abstract="   ",
                url="https://doi.org/10.1000/meta2",
            ),
        ]

    def _fake_request(self, *args, **kwargs):
        return SimpleNamespace(status_code=200, json=lambda: {"message": {"items": []}})

    monkeypatch.setattr(crossref_mod.CrossrefBackend, "search", _fake_search)
    monkeypatch.setattr(crossref_mod.CrossrefBackend, "_request", _fake_request)

    svc = WorkspaceService(ws.root)
    # Default limit when omitted is 10
    res_default = svc.search("p-search", query="hydrology")
    assert res_default["ok"] is True
    assert seen_limits[-1] == 10
    first, second = res_default["results"]
    assert first["authors"] == ["Alice Chen", "Bob Smith"]
    assert first["year"] == 2025
    assert first["venue"] == "Journal of Hydrology"
    assert first["journal"] == "Journal of Hydrology"
    assert first["abstract"] == "We evaluate surrogate accuracy across 50 basins."
    assert first["reading_scope"] == "abstract-only"

    assert second["authors"] == ["Carol Lee"]
    assert second["year"] == 2024
    assert second["venue"] == "Water Resources Research"
    assert second["journal"] == "Water Resources Research"
    assert second["abstract"] == ""
    assert second["reading_scope"] == "metadata-only"

    # Backward-compatible underscore aliases resolve to canonical hyphenated scopes
    assert resolve_reading_scope({"reading_scope": "abstract_only"}) == "abstract-only"
    assert resolve_reading_scope({"reading_scope": "metadata_only"}) == "metadata-only"
    assert resolve_reading_scope({"reading_scope": "abstract_only", "reading_level": "metadata-only"}) == "metadata-only"

    # No host root leak
    assert str(tmp_path) not in json.dumps(res_default)

    # Limit up to 25 accepted; <1, >25, bool rejected
    server = WorkspaceServer(ws.root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        csrf = _fetch_csrf(base)
        code_25, res_25 = _post_json(
            f"{base}/api/v1/projects/p-search/search",
            {"query": "hydrology", "limit": 25},
            csrf=csrf,
            origin=base,
        )
        assert code_25 == 200
        assert res_25["ok"] is True
        assert seen_limits[-1] == 25

        for bad_limit in (0, -1, 26, True):
            code_bad, res_bad = _post_json(
                f"{base}/api/v1/projects/p-search/search",
                {"query": "hydrology", "limit": bad_limit},
                csrf=csrf,
                origin=base,
            )
            assert code_bad == 400
            assert res_bad["ok"] is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_crossref_backend_search_requests_abstract_and_strips_jats(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-cr-abs", title="Crossref Abstract Select")

    captured_params: list[dict] = []

    def _fake_http_request(method: str, url: str, *, params=None, timeout=None, headers=None):
        assert method == "get"
        captured_params.append(dict(params or {}))
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {
                "message": {
                    "items": [
                        {
                            "DOI": "10.1029/2025WR000123",
                            "title": ["JATS Abstract Hydrological Study"],
                            "author": [{"family": "Zhang", "given": "Li"}],
                            "issued": {"date-parts": [[2025, 3, 1]]},
                            "container-title": ["Water Resources Research"],
                            "type": "journal-article",
                            "is-referenced-by-count": 7,
                            "abstract": "<jats:title>Abstract</jats:title><jats:p>Quantifies <jats:italic>basin</jats:italic> flood resilience.</jats:p>",
                        }
                    ]
                }
            },
        )

    monkeypatch.setattr(crossref_mod, "http_request", _fake_http_request)

    res = WorkspaceService(ws.root).search("p-cr-abs", query="basin flood resilience")
    assert res["ok"] is True
    assert len(captured_params) == 1
    assert "abstract" in str(captured_params[0].get("select", "")).split(",")
    assert len(res["results"]) == 1
    hit = res["results"][0]
    assert hit["doi"] == "10.1029/2025wr000123"
    assert hit["abstract"] == "AbstractQuantifies basin flood resilience." or hit["abstract"] == "Abstract Quantifies basin flood resilience."
    assert "Quantifies basin flood resilience." in hit["abstract"]
    assert "<jats:" not in hit["abstract"]
    assert hit["reading_scope"] == "abstract-only"


# ---------------------------------------------------------------------------
# 2. Archive triggers stale_impact
# ---------------------------------------------------------------------------


def test_archive_source_triggers_stale_impact_and_unarchive_clears(tmp_path: Path):
    root = tmp_path / "ws"
    ws = Workspace(root)
    ws.create_project(id="p-arch", title="Archive Staleness")

    (root / "fig.png").write_bytes(b"PNGv1")
    (root / "paper.md").write_text("# Draft\n", encoding="utf-8")
    fig = ws.register_artifact("p-arch", path="fig.png", role="figure")["id"]
    ms = ws.register_artifact("p-arch", path="paper.md", role="main_manuscript")["id"]

    s_dep = ws.add_record("p-arch", kind="source", data={"title": "Dep Source", "locator": "https://doi.org/10.1/d", "reading_scope": "full-text"})["id"]
    s_claim = ws.add_record("p-arch", kind="source", data={"title": "Claim Source", "locator": "https://doi.org/10.1/c", "reading_scope": "full-text"})["id"]
    s_unused = ws.add_record("p-arch", kind="source", data={"title": "Unused Source", "locator": "https://doi.org/10.1/u", "reading_scope": "metadata-only"})["id"]

    ws.add_dependency("p-arch", upstream_kind="source", upstream_id=s_dep, downstream_kind="figure", downstream_id=fig, relation="supports")
    ws.add_dependency("p-arch", upstream_kind="figure", upstream_id=fig, downstream_kind="manuscript", downstream_id=ms, relation="feeds")
    claim_id = ws.add_record("p-arch", kind="claim", data={"text": "Claim grounded in s_claim", "source_ids": [s_claim], "claim_level": "full-text"})["id"]

    # Archiving an unused source does NOT mark anything stale
    ws.add_record("p-arch", kind="source_curation", data={"source_id": s_unused, "archived": True})
    assert ws.compute_stale_impact("p-arch")["has_stale"] is False

    # Archiving s_dep emits upstream_archived and propagates to fig + ms
    ws.add_record("p-arch", kind="source_curation", data={"source_id": s_dep, "archived": True})
    impact_dep = ws.compute_stale_impact("p-arch")
    assert impact_dep["has_stale"] is True
    src_node = next(n for n in impact_dep["stale_nodes"] if n["kind"] == "source" and n["id"] == s_dep)
    assert src_node["direct"] is True
    assert "upstream_archived" in src_node["triggers"]
    assert fig in impact_dep["stale_figure_ids"]
    assert ms in impact_dep["stale_manuscript_ids"]

    # Archiving s_claim marks claim stale via upstream_archived
    ws.add_record("p-arch", kind="source_curation", data={"source_id": s_claim, "archived": True})
    impact_both = ws.compute_stale_impact("p-arch")
    assert claim_id in impact_both["stale_claim_ids"]
    claim_src_node = next(n for n in impact_both["stale_nodes"] if n["kind"] == "source" and n["id"] == s_claim)
    assert "upstream_archived" in claim_src_node["triggers"]

    # Unarchiving via newer source_curation clears stale_impact
    ws.add_records_batch(
        "p-arch",
        kind="source_curation",
        items=[{"source_id": s_dep, "archived": False}, {"source_id": s_claim, "archived": False}],
    )
    assert ws.compute_stale_impact("p-arch")["has_stale"] is False


def test_archive_source_propagates_through_evidence_artifact_to_figure(tmp_path: Path):
    root = tmp_path / "ws"
    ws = Workspace(root)
    ws.create_project(id="p-arch-ev", title="Archive Evidence Propagation")

    (root / "notes.md").write_text("Key basin observation.\n", encoding="utf-8")
    (root / "fig_ev.png").write_bytes(b"PNGv1")

    s_ev = ws.add_record(
        "p-arch-ev",
        kind="source",
        data={"title": "Evidence Source", "locator": "https://doi.org/10.1/ev", "reading_scope": "full-text"},
    )["id"]
    ev_art = ws.register_artifact("p-arch-ev", path="notes.md", role="evidence", source_record_id=s_ev)["id"]
    fig = ws.register_artifact("p-arch-ev", path="fig_ev.png", role="figure")["id"]
    ws.add_dependency(
        "p-arch-ev",
        upstream_kind="artifact",
        upstream_id=ev_art,
        downstream_kind="figure",
        downstream_id=fig,
        relation="supports",
    )

    assert ws.compute_stale_impact("p-arch-ev")["has_stale"] is False

    ws.add_record("p-arch-ev", kind="source_curation", data={"source_id": s_ev, "archived": True})
    impact = ws.compute_stale_impact("p-arch-ev")
    assert impact["has_stale"] is True
    src_node = next(n for n in impact["stale_nodes"] if n["kind"] == "source" and n["id"] == s_ev)
    assert src_node["direct"] is True
    assert "upstream_archived" in src_node["triggers"]
    assert ev_art in impact["stale_artifact_ids"]
    assert fig in impact["stale_figure_ids"]
    fig_node = next(n for n in impact["stale_nodes"] if n["kind"] == "figure" and n["id"] == fig)
    assert fig_node["direct"] is False
    assert f"supports:artifact:{ev_art}" in fig_node["triggers"]

    ws.add_record("p-arch-ev", kind="source_curation", data={"source_id": s_ev, "archived": False})
    assert ws.compute_stale_impact("p-arch-ev")["has_stale"] is False


# ---------------------------------------------------------------------------
# 3. One-click stale dependency relink/resolve (core, service, server)
# ---------------------------------------------------------------------------


def test_relink_dependency_superseded_chain_inplace_hash_cycles_and_csrf_route(tmp_path: Path):
    root = tmp_path / "ws"
    ws = Workspace(root)
    ws.create_project(id="p-relink", title="Relink Test")

    data_path = root / "data.csv"
    fig_path = root / "fig.png"
    inplace_path = root / "inplace.csv"
    data_path.write_text("x\n1\n", encoding="utf-8")
    fig_path.write_bytes(b"PNG")
    inplace_path.write_text("v1", encoding="utf-8")

    a1 = ws.register_artifact("p-relink", path="data.csv", role="analysis")["id"]
    fig = ws.register_artifact("p-relink", path="fig.png", role="figure")["id"]
    inp = ws.register_artifact("p-relink", path="inplace.csv", role="analysis")["id"]

    dep_sup = ws.add_dependency("p-relink", upstream_kind="artifact", upstream_id=a1, downstream_kind="figure", downstream_id=fig, relation="renders")
    dep_inp = ws.add_dependency("p-relink", upstream_kind="artifact", upstream_id=inp, downstream_kind="figure", downstream_id=fig, relation="feeds")

    # Supersede a1 -> a2 -> a3
    data_path.write_text("x\n2\n", encoding="utf-8")
    a2 = ws.register_artifact("p-relink", path="data.csv", role="analysis")["id"]
    data_path.write_text("x\n3\n", encoding="utf-8")
    a3 = ws.register_artifact("p-relink", path="data.csv", role="analysis")["id"]
    h3 = file_hash(data_path)

    # In-place modification without re-registering
    inplace_path.write_text("v2", encoding="utf-8")
    h_inp2 = file_hash(inplace_path)

    assert ws.compute_stale_impact("p-relink")["has_stale"] is True

    # Server route enforces CSRF + trusted origin and performs relink
    server = WorkspaceServer(root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        csrf = _fetch_csrf(base)

        # Missing CSRF -> 403
        code_no_csrf, _ = _post_json(f"{base}/api/v1/projects/p-relink/dependencies/{dep_sup['id']}/relink", {}, origin=base)
        assert code_no_csrf == 403

        # Untrusted origin -> 403
        code_bad_orig, _ = _post_json(
            f"{base}/api/v1/projects/p-relink/dependencies/{dep_sup['id']}/relink",
            {},
            csrf=csrf,
            origin="http://evil.example",
        )
        assert code_bad_orig == 403

        # Relink superseded chain a1 -> a3
        code_ok, res_sup = _post_json(
            f"{base}/api/v1/projects/p-relink/dependencies/{dep_sup['id']}/relink",
            {},
            csrf=csrf,
            origin=base,
        )
        assert code_ok == 200
        assert res_sup["ok"] is True
        assert res_sup["relinked"] is True
        assert res_sup["dependency"]["upstream_id"] == a3
        assert res_sup["dependency"]["upstream_sha256"] == h3

        # Relink in-place modified artifact updates upstream_sha256
        code_inp, res_inp = _post_json(
            f"{base}/api/v1/projects/p-relink/dependencies/{dep_inp['id']}/relink",
            {},
            csrf=csrf,
            origin=base,
        )
        assert code_inp == 200
        assert res_inp["dependency"]["upstream_id"] == inp
        assert res_inp["dependency"]["upstream_sha256"] == h_inp2
        assert res_inp["hash_updated"] is True

        # Unknown dependency returns 400 / not_found
        code_miss, res_miss = _post_json(
            f"{base}/api/v1/projects/p-relink/dependencies/nonexistent/relink",
            {},
            csrf=csrf,
            origin=base,
        )
        assert code_miss == 400
        assert res_miss["code"] == "not_found"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_crossref_backend_search_requests_abstract_and_strips_jats(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-cr-abs", title="Crossref Abstract Select")

    captured_params: list[dict] = []

    def _fake_http_request(method: str, url: str, *, params=None, timeout=None, headers=None):
        assert method == "get"
        captured_params.append(dict(params or {}))
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {
                "message": {
                    "items": [
                        {
                            "DOI": "10.1029/2025WR000123",
                            "title": ["JATS Abstract Hydrological Study"],
                            "author": [{"family": "Zhang", "given": "Li"}],
                            "issued": {"date-parts": [[2025, 3, 1]]},
                            "container-title": ["Water Resources Research"],
                            "type": "journal-article",
                            "is-referenced-by-count": 7,
                            "abstract": "<jats:title>Abstract</jats:title><jats:p>Quantifies <jats:italic>basin</jats:italic> flood resilience.</jats:p>",
                        }
                    ]
                }
            },
        )

    monkeypatch.setattr(crossref_mod, "http_request", _fake_http_request)

    res = WorkspaceService(ws.root).search("p-cr-abs", query="basin flood resilience")
    assert res["ok"] is True
    assert len(captured_params) == 1
    assert "abstract" in str(captured_params[0].get("select", "")).split(",")
    assert len(res["results"]) == 1
    hit = res["results"][0]
    assert hit["doi"] == "10.1029/2025wr000123"
    assert hit["abstract"] == "AbstractQuantifies basin flood resilience." or hit["abstract"] == "Abstract Quantifies basin flood resilience."
    assert "Quantifies basin flood resilience." in hit["abstract"]
    assert "<jats:" not in hit["abstract"]
    assert hit["reading_scope"] == "abstract-only"

    # Cycle in superseded_by chain fails closed with conflict
    with ws.db(write=True) as db:
        row = db.execute("SELECT body FROM artifacts WHERE id=?", (a3,)).fetchone()
        body = json.loads(row[0])
        body["superseded_by"] = a1
        db.execute("UPDATE artifacts SET body=? WHERE id=?", (json.dumps(body), a3))
    with pytest.raises(WorkspaceError) as exc_cyc:
        ws.relink_dependency("p-relink", dep_sup["id"])
    assert exc_cyc.value.code == "conflict"


# ---------------------------------------------------------------------------
# 4. CLI parity & open fast-path
# ---------------------------------------------------------------------------


def test_cli_parity_bootstrap_and_source_batches_and_open_fast_path(tmp_path: Path, monkeypatch, capsys):
    root = tmp_path / "ws"
    ws = Workspace(root)
    ws.create_project(id="p-cli", title="CLI Parity")
    s1 = ws.add_record("p-cli", kind="source", data={"title": "Source One", "locator": "https://doi.org/10.1/s1"})["id"]

    # Legacy build_parser() must not collide with workspace source subcommands
    assert legacy_cli_mod.build_parser() is not None

    # 1. project bootstrap --dry-run does not call search backend or mutate DB
    monkeypatch.setattr(bootstrap_mod, "_search_backend", lambda *a, **k: pytest.fail("dry-run must not search"))
    rc_dry = cli_entry_mod.main(
        ["project", "bootstrap", "--root", str(root), "--project", "p-cli", "--topic", "flood surrogate", "--limit", "5", "--dry-run", "--json"]
    )
    assert rc_dry == 0
    out_dry = json.loads(capsys.readouterr().out)
    assert out_dry["ok"] is True and out_dry["dry_run"] is True and out_dry["limit"] == 5

    # 2. project bootstrap real path
    monkeypatch.setattr(
        bootstrap_mod,
        "_search_backend",
        lambda backend, q, limit: [SearchResult(title="Boot Paper", doi="10.1000/boot", year=2025, venue="JoH", abstract="Abs")] if backend == "openalex" else [],
    )
    rc_boot = cli_entry_mod.main(
        ["project", "bootstrap", "--root", str(root), "--project", "p-cli", "--topic", "flood surrogate", "--limit", "3"]
    )
    assert rc_boot == 0
    out_boot = json.loads(capsys.readouterr().out)
    assert out_boot["ok"] is True and out_boot["added_count"] == 1

    # 3. source curate-batch & source screen-batch (and >50 item cap)
    curate_file = tmp_path / "curate.json"
    curate_file.write_text(json.dumps([{"source_id": s1, "category": "Hydrology", "archived": False}]), encoding="utf-8")
    rc_cur = cli_entry_mod.main(
        ["source", "curate-batch", "--root", str(root), "--project", "p-cli", "--file", str(curate_file)]
    )
    assert rc_cur == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1

    screen_file = tmp_path / "screen.json"
    screen_file.write_text(
        json.dumps({"items": [{"source_id": s1, "decision": "include", "rationale": "Relevant"}]}),
        encoding="utf-8",
    )
    rc_scr = cli_entry_mod.main(
        ["source", "screen-batch", "--root", str(root), "--project", "p-cli", "--file", str(screen_file)]
    )
    assert rc_scr == 0
    assert json.loads(capsys.readouterr().out)["count"] == 1

    too_many = tmp_path / "too_many.json"
    too_many.write_text(json.dumps([{"source_id": s1, "category": "x"}] * 51), encoding="utf-8")
    rc_51 = cli_entry_mod.main(
        ["source", "curate-batch", "--root", str(root), "--project", "p-cli", "--file", str(too_many)]
    )
    assert rc_51 == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    # Oversized batch file is rejected via stat().st_size before read_text()
    oversized = tmp_path / "oversized_batch.json"
    oversized.write_bytes(b" " * (workspace_cli_mod.MAX_BATCH_BYTES + 1))
    orig_read_text = Path.read_text

    def _forbid_oversized_read(self: Path, *args, **kwargs):
        if self == oversized:
            raise AssertionError("read_text must not be called on oversized batch file")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _forbid_oversized_read)
    rc_big = cli_entry_mod.main(
        ["source", "curate-batch", "--root", str(root), "--project", "p-cli", "--file", str(oversized)]
    )
    assert rc_big == 1
    out_big = json.loads(capsys.readouterr().out)
    assert out_big["ok"] is False
    assert "too large" in out_big["error"].lower()
    monkeypatch.undo()

    # 4. open fast-path never imports research_hub.cli and preserves all flags
    orig_import = builtins.__import__

    def _forbid_legacy_cli(name, *args, **kwargs):
        assert name != "research_hub.cli", "open fast-path must not import legacy research_hub.cli"
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _forbid_legacy_cli)
    with pytest.raises(SystemExit) as help_exit:
        cli_entry_mod.main(["open", "--help"])
    assert help_exit.value.code == 0
    help_text = capsys.readouterr().out
    for flag in ("--dir", "--demo", "--port", "--no-browser", "--human-approve", "--obsidian-vault", "--library-snapshot"):
        assert flag in help_text

    vault = tmp_path / "vault"
    vault.mkdir()
    snap = tmp_path / "snap.json"
    snap.write_text("{}", encoding="utf-8")
    open_dir = tmp_path / "open-ws"
    launched: list[tuple[Path, dict]] = []
    monkeypatch.setattr("research_hub.workspace.open_cli.serve_workspace", lambda r, **kw: launched.append((Path(r), kw)))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stderr.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: "enable local review")
    rc_open = cli_entry_mod.main(
        [
            "open",
            "--dir", str(open_dir),
            "--demo",
            "--port", "0",
            "--no-browser",
            "--human-approve",
            "--obsidian-vault", str(vault),
            "--library-snapshot", str(snap),
        ]
    )
    assert rc_open == 0
    assert len(launched) == 1
    assert launched[0][0] == open_dir.resolve()
    assert launched[0][1]["port"] == 0
    assert launched[0][1]["open_browser"] is False
    assert launched[0][1]["human"] is True
    assert launched[0][1]["obsidian_vault"] == str(vault)
    assert launched[0][1]["library_snapshot"] == str(snap)


# ---------------------------------------------------------------------------
# 5. Vault snapshot 8192 chunking & vault_search single read per file
# ---------------------------------------------------------------------------


def test_library_snapshot_8192_chunk_and_vault_search_single_read(tmp_path: Path, monkeypatch):
    # Library snapshot reads in up to 8192-byte chunks while capping at MAX_FRONTMATTER_BYTES
    note = tmp_path / "large_fm.md"
    fm_body = "---\ntitle: Chunk Test\nsummary: " + ("x" * 2500) + "\n---\nBody text\n"
    note.write_text(fm_body, encoding="utf-8")

    read_sizes: list[int] = []
    orig_os_read = os.read

    def _spy_read(fd: int, n: int) -> bytes:
        read_sizes.append(n)
        return orig_os_read(fd, n)

    monkeypatch.setattr(library_snapshot_mod.os, "read", _spy_read)
    fm, _digest, _st = library_snapshot_mod._extract_frontmatter_incremental(note)
    assert fm is not None and fm["title"] == "Chunk Test"
    assert len(read_sizes) == 1
    assert read_sizes[0] > 512

    # vault_search reads each .md file once per search pass
    import research_hub.vault_search as vs_mod

    vault_root = tmp_path / "vault"
    raw = vault_root / "raw"
    (raw / "alpha").mkdir(parents=True)
    for idx in range(3):
        (raw / "alpha" / f"p{idx}.md").write_text(
            f'---\ntitle: "Flood Note {idx}"\ntopic_cluster: "alpha"\nstatus: unread\n---\nBody {idx}\n',
            encoding="utf-8",
        )
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps({"knowledge_base": {"root": str(vault_root), "raw": str(raw)}}), encoding="utf-8")
    monkeypatch.setenv("RESEARCH_HUB_CONFIG", str(cfg_path))

    read_counts: dict[str, int] = {}
    orig_read_text = Path.read_text

    def _spy_read_text(self: Path, *args, **kwargs):
        if self.suffix == ".md":
            read_counts[self.name] = read_counts.get(self.name, 0) + 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _spy_read_text)
    hits_title = vs_mod.search_vault("flood", cluster="alpha", status="unread", full_text=False)
    assert len(hits_title) == 3
    assert read_counts == {"p0.md": 1, "p1.md": 1, "p2.md": 1}

    read_counts.clear()
    hits_full = vs_mod.search_vault("Body 1", full_text=True)
    assert [h["slug"] for h in hits_full] == ["p1"]
    assert read_counts == {"p0.md": 1, "p1.md": 1, "p2.md": 1}


# ---------------------------------------------------------------------------
# 6. Zotero per-call dedup cache (zero cross-request stale caching)
# ---------------------------------------------------------------------------


def test_zotero_dedup_cache_within_call_only(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-zot", title="Zotero Cache")
    # Two sources with same normalized DOI + two with same title (no DOI)
    ws.add_record("p-zot", kind="source", data={"title": "Dup DOI A", "locator": "https://doi.org/10.1/dup", "doi": "10.1/dup"})
    ws.add_record("p-zot", kind="source", data={"title": "Dup DOI B", "locator": "https://doi.org/10.1/DUP", "doi": "https://doi.org/10.1/DUP"})
    ws.add_record("p-zot", kind="source", data={"title": "Same Title Only", "locator": "urn:1"})
    ws.add_record("p-zot", kind="source", data={"title": "Same Title Only", "locator": "urn:2"})

    cfg = tmp_path / "integrations.json"
    cfg.write_text(
        json.dumps({"zotero": {"api_key": "secret-key", "library_id": "12345", "library_type": "user"}}),
        encoding="utf-8",
    )
    hooks = sync_hooks_mod.WorkspaceSyncHooks(ws, integrations_mod.LocalIntegrationsManager(cfg))

    queries_per_call: list[list[str]] = []

    class _FakeZot:
        def __init__(self, _lib_id, _lib_type, _api_key):
            self.queries: list[str] = []
            queries_per_call.append(self.queries)

        def collections(self):
            return []

        def items(self, q: str = "", limit: int = 5):
            self.queries.append(q)
            if "10.1/dup" in q.lower():
                return [{"key": "Z_DUP", "data": {"key": "Z_DUP", "DOI": "10.1/dup", "title": "Dup DOI A"}}]
            return [{"key": "Z_TITLE", "data": {"key": "Z_TITLE", "title": "Same Title Only"}}]

        def create_collections(self, cols):
            return {"successful": {"0": {"key": "C1"}}}

        def update_item(self, item):
            return True

    monkeypatch.setattr(sync_hooks_mod, "_get_zotero_client", _FakeZot)

    res1 = hooks.sync_zotero("p-zot", {"dry_run": True})
    assert res1["duplicates"] == 4
    # Only 2 remote queries (once for DOI 10.1/dup, once for title "Same Title Only")
    assert len(queries_per_call[0]) == 2

    # Second independent call must NOT reuse stale cache from the first call
    res2 = hooks.sync_zotero("p-zot", {"dry_run": True})
    assert res2["duplicates"] == 4
    assert len(queries_per_call[1]) == 2


# ---------------------------------------------------------------------------
# 7. Task skill routing & input_hash + Delivery ZIP entry preview
# ---------------------------------------------------------------------------


def test_task_skill_routing_input_hash_and_delivery_zip_preview(tmp_path: Path):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-task", title="Task & Delivery")
    s1 = ws.add_record("p-task", kind="source", data={"title": "Paper 1", "locator": "https://doi.org/10.1/p1"})["id"]

    tasks = TaskService(ws)
    # Default synthesize skill is literature-triage-matrix
    t_default = tasks.create("p-task", operation="synthesize", selected_source_ids=[s1])
    assert t_default["request"]["skill"] == "literature-triage-matrix"
    # Raw DB task dict keeps exact existing schema (no extra top-level input_hash in raw DB)
    assert "input_hash" not in t_default

    # Explicit paper-summarize skill on synthesize
    t_sum = tasks.create("p-task", operation="synthesize", selected_source_ids=[s1], skill="paper-summarize")
    assert t_sum["request"]["skill"] == "paper-summarize"
    handoff_pkt = tasks.handoff(t_sum["id"])
    assert handoff_pkt["packet"]["skill"] == "paper-summarize"
    assert "skills/paper-summarize/SKILL.md" in handoff_pkt["packet"]["skill_material"]

    # Invalid skill or skill on non-synthesize rejected
    with pytest.raises(WorkspaceError):
        tasks.create("p-task", operation="synthesize", skill="bad-skill")
    with pytest.raises(WorkspaceError):
        tasks.create("p-task", operation="review", skill="paper-summarize")

    # Prepare an accepted task & execute delivery ZIP
    cand = tmp_path / "ws" / "summary.md"
    cand.write_text("# Summary\nBounded evidence.\n", encoding="utf-8")
    t_done = tasks.import_result(
        t_sum["id"],
        prose="Bounded summary prose.",
        artifacts=[{"path": "summary.md", "sha256": file_hash(cand)}],
        input_hash=digest(t_sum["request"]),
    )
    t_acc = tasks.decide(
        t_done["id"],
        outcome="accept",
        actor="Wenyu",
        rationale="Verified",
        action_hash=t_done["action_hash"],
        proof=_LOCAL_HUMAN,
    )
    actions = ActionService(ws)
    act = actions.prepare_delivery("p-task", task_ids=[t_acc["id"]])
    actions.decide(
        act["id"],
        outcome="accept",
        actor="Wenyu",
        rationale="Approve ZIP",
        action_hash=act["action_hash"],
        proof=_LOCAL_HUMAN,
    )
    done_act = actions.execute(act["id"])
    receipt = done_act["receipt"]
    assert receipt["total_entries"] == 2
    assert [e["name"] for e in receipt["entries"]] == ["candidates/summary.md", "delivery.json"]
    assert all(isinstance(e["size"], int) and e["size"] > 0 for e in receipt["entries"])
    assert str(tmp_path) not in json.dumps(receipt)

    # Server exposes input_hash on serialized tasks & GET /actions/<id>/preview
    server = WorkspaceServer(ws.root, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        csrf = _fetch_csrf(base)

        code_proj, snap = _get_json(f"{base}/api/v1/projects/p-task")
        assert code_proj == 200
        assert all(t["input_hash"] == digest(t["request"]) for t in snap["tasks"])

        code_task, task_show = _get_json(f"{base}/api/v1/tasks/{t_sum['id']}")
        assert code_task == 200
        assert task_show["task"]["input_hash"] == digest(t_sum["request"])

        code_create, task_created = _post_json(
            f"{base}/api/v1/projects/p-task/tasks",
            {"operation": "synthesize", "selected_source_ids": [s1], "skill": "paper-summarize"},
            csrf=csrf,
            origin=base,
        )
        assert code_create == 200
        assert task_created["task"]["input_hash"] == digest(task_created["task"]["request"])
        assert task_created["task"]["request"]["skill"] == "paper-summarize"

        code_prev, prev = _get_json(f"{base}/api/v1/projects/p-task/actions/{act['id']}/preview")
        assert code_prev == 200
        assert prev["ok"] is True
        assert prev["action_id"] == act["id"]
        assert prev["total_entries"] == 2
        assert [e["name"] for e in prev["entries"]] == ["candidates/summary.md", "delivery.json"]
        assert str(tmp_path) not in json.dumps(prev)

        # Reject query parameters & untrusted origin
        code_q, _ = _get_json(f"{base}/api/v1/projects/p-task/actions/{act['id']}/preview?foo=1")
        assert code_q == 400
        code_orig, _ = _get_json(
            f"{base}/api/v1/projects/p-task/actions/{act['id']}/preview",
            headers={"Host": f"127.0.0.1:{server.server_port}", "Origin": "http://evil.example"},
        )
        assert code_orig == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_crossref_backend_search_requests_abstract_and_strips_jats(tmp_path: Path, monkeypatch):
    ws = Workspace(tmp_path / "ws")
    ws.create_project(id="p-cr-abs", title="Crossref Abstract Select")

    captured_params: list[dict] = []

    def _fake_http_request(method: str, url: str, *, params=None, timeout=None, headers=None):
        assert method == "get"
        captured_params.append(dict(params or {}))
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {
                "message": {
                    "items": [
                        {
                            "DOI": "10.1029/2025WR000123",
                            "title": ["JATS Abstract Hydrological Study"],
                            "author": [{"family": "Zhang", "given": "Li"}],
                            "issued": {"date-parts": [[2025, 3, 1]]},
                            "container-title": ["Water Resources Research"],
                            "type": "journal-article",
                            "is-referenced-by-count": 7,
                            "abstract": "<jats:title>Abstract</jats:title><jats:p>Quantifies <jats:italic>basin</jats:italic> flood resilience.</jats:p>",
                        }
                    ]
                }
            },
        )

    monkeypatch.setattr(crossref_mod, "http_request", _fake_http_request)

    res = WorkspaceService(ws.root).search("p-cr-abs", query="basin flood resilience")
    assert res["ok"] is True
    assert len(captured_params) == 1
    assert "abstract" in str(captured_params[0].get("select", "")).split(",")
    assert len(res["results"]) == 1
    hit = res["results"][0]
    assert hit["doi"] == "10.1029/2025wr000123"
    assert hit["abstract"] == "AbstractQuantifies basin flood resilience." or hit["abstract"] == "Abstract Quantifies basin flood resilience."
    assert "Quantifies basin flood resilience." in hit["abstract"]
    assert "<jats:" not in hit["abstract"]
    assert hit["reading_scope"] == "abstract-only"

    # Cap at 200 entries while reporting full total_entries
    big_zip = tmp_path / "big.zip"
    with zipfile.ZipFile(big_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for i in range(205):
            zf.writestr(f"candidates/f_{i:03d}.txt", b"x")
    entries, total = ActionService._inspect_delivery_zip_entries(big_zip)
    assert len(entries) == 200
    assert total == 205

    # Corrupt ZIP archive raises clean WorkspaceError("invalid_archive")
    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"not a zip archive")
    with pytest.raises(WorkspaceError) as exc_bad_zip:
        ActionService._inspect_delivery_zip_entries(bad_zip)
    assert exc_bad_zip.value.code == "invalid_archive"
