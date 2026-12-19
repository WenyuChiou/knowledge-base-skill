"""The evidence page sees the chosen paper file without creating workspace claims."""
import hashlib
import json
import os
import threading
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from research_hub.workspace.server import WorkspaceServer
from research_hub.workspace.service import WorkspaceService


@pytest.fixture()
def project(tmp_path):
    svc = WorkspaceService(tmp_path)
    svc.workspace.create_project(id="paper", title="Project")
    path = svc.workspace.project_dir("paper") / ".paper" / "claims.yml"
    path.parent.mkdir(exist_ok=True)
    return svc, path


def write(path, rows):
    path.write_text(json.dumps({"claims": rows, "internal": "PRIVATE_FIELD"}), encoding="utf-8")


def gap(i):
    return {"id": f"C{i}", "status": "gap", "text": f"Question {i}",
            "gap_reason": "待查全文", "internal": "PRIVATE_FIELD"}


def read(svc):
    return svc.dispatch("project", "web-paper-memory", {"project_id": "paper"})


def test_scoped_preview_and_real_endpoint(project):
    svc, path = project
    write(path, [{"id": "C1", "text": "Preliminary", "status": "draft",
                  "evidence_artifacts": ["example.bib"]}, gap(2)])
    data = path.read_bytes()
    with WorkspaceServer(svc.workspace.root, port=0) as server:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/api/v1/projects/paper/paper-memory"
            with urlopen(url, timeout=8) as response:
                result = json.load(response)
            with pytest.raises(HTTPError) as error:
                urlopen(url+"?path=another.yml", timeout=8)
            assert error.value.code == 400
        finally:
            server.shutdown()
            t.join(5)
    assert result["total"] == 2 and result["counts"]["gap"] == result["counts"]["draft"] == 1
    assert result["sha256"] == hashlib.sha256(data).hexdigest()
    assert result["rows"][0] == {"id": "C2", "status": "gap", "text": "Question 2", "gap_reason": "待查全文"}
    assert "PRIVATE_FIELD" not in json.dumps(result)
    assert "Question 2" not in json.dumps(svc.dispatch("project", "show", {"project_id": "paper"}))
    assert path.read_bytes() == data and not svc.workspace.records("paper")


def test_no_fallback_to_another_projects_file(project):
    svc, path = project
    root = svc.workspace.root / ".paper" / "claims.yml"
    root.parent.mkdir()
    write(root, [gap(21)])
    write(path, [gap(2)])
    assert read(svc)["state"] == "ambiguous"
    svc.workspace.create_project(id="second", title="Another")
    path.unlink()
    assert read(svc)["state"] == "absent"
    assert "Question" not in json.dumps(read(svc))


@pytest.mark.parametrize("bad", ["claims: bad", "claims: [", "claims: [PRIVATE_FIELD]", "claims: 1\nclaims: []"])
def test_unreadable_claims_never_mean_an_empty_valid_list(project, bad):
    svc, path = project
    path.write_text(bad, encoding="utf-8")
    result = read(svc)
    assert result == {"ok": True, "state": "invalid"}
    report = svc.dispatch("project", "submission-readiness", {"project_id": "paper"})
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["paper_memory.validation"]["status"] == "block"
    assert checks["paper_memory.unresolved_gaps"]["status"] != "pass"


def test_preview_is_bounded_and_refreshes_or_expires(project):
    svc, path = project
    write(path, [gap(i) for i in range(60)])
    before = read(svc)
    assert before["total"] == 60 and len(before["rows"]) == 20
    write(path, [gap(1), gap(1)])
    assert read(svc)["state"] == "invalid"
    write(path, [gap(19)])
    after = read(svc)
    assert after["sha256"] != before["sha256"] and after["rows"][0]["id"] == "C19"
    path.unlink()
    assert read(svc)["state"] == "absent"


def test_private_data_is_not_read_across_roots(project, tmp_path):
    svc, path = project
    other = tmp_path.parent / (tmp_path.name + "-other.yml")
    write(other, [gap(45)])
    try:
        path.symlink_to(other)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert read(svc) == {"ok": True, "state": "invalid"}


def test_changed_and_oversized_claim_files_are_not_exposed(project, monkeypatch):
    from research_hub.workspace import core
    svc, path = project
    path.write_bytes(b" " * (1024 * 1024 + 1))
    assert read(svc) == {"ok": True, "state": "too_large"}
    write(path, [gap(8)])
    monkeypatch.setattr(core, "file_hash", lambda _: "0" * 64)
    assert read(svc) == {"ok": True, "state": "changed"}


def test_repeat_preview_reuses_only_one_project_projection_per_service(project, monkeypatch):
    from research_hub.workspace import paper_view

    svc, path = project
    write(path, [gap(i) for i in range(24)])
    svc.workspace.create_project(id="second", title="Second")
    other = svc.workspace.project_dir("second") / ".paper" / "claims.yml"
    other.parent.mkdir(exist_ok=True)
    other.write_bytes(path.read_bytes())
    loads = 0
    original = paper_view.yaml.load

    def count_loads(*args, **kwargs):
        nonlocal loads
        loads += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(paper_view.yaml, "load", count_loads)
    first = read(svc)
    first["rows"][0]["text"] = "modified by caller"
    first["counts"]["gap"] = 0
    repeat = read(svc)
    assert repeat["rows"][0]["text"] == "Question 0"
    assert repeat["counts"]["gap"] == 24 and len(repeat["rows"]) == 20
    assert loads == 1
    assert read(WorkspaceService(svc.workspace.root)) == repeat
    assert loads == 2
    second = svc.dispatch("project", "web-paper-memory", {"project_id": "second"})
    assert second["relative_path"] != repeat["relative_path"]
    assert loads == 3
    assert read(svc) == repeat and loads == 4


def test_repeat_preview_checks_bytes_and_authority_before_reuse(project, monkeypatch):
    from research_hub.workspace import core

    svc, path = project
    write(path, [gap(1)])
    stat = path.stat()
    first = read(svc)
    write(path, [gap(2)])
    assert path.stat().st_size == stat.st_size
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    # The file changed between the authority's hash and the view's read.
    with monkeypatch.context() as patch:
        patch.setattr(core, "file_hash", lambda _: first["sha256"])
        assert read(svc) == {"ok": True, "state": "changed"}
    assert read(svc)["rows"][0]["id"] == "C2"
    path.write_text("claims: []\nclaims: []", encoding="utf-8")
    assert read(svc) == {"ok": True, "state": "invalid"}
    write(path, [gap(2)])
    assert read(svc)["rows"][0]["id"] == "C2"
    svc.workspace.configure_project("paper", paper_dir_scope="none")
    assert read(svc) == {"ok": True, "state": "absent"}


@pytest.mark.parametrize("replacement", ["claims: []\n", "claims: ["])
def test_change_during_readiness_never_clears_gaps(project, monkeypatch, replacement):
    from research_hub import paper_memory

    svc, path = project
    write(path, [gap(2)])
    original = paper_memory.validate_claims_file

    def change_after_validation(*args, **kwargs):
        result = original(*args, **kwargs)
        path.write_text(replacement, encoding="utf-8")
        return result

    monkeypatch.setattr(paper_memory, "validate_claims_file", change_after_validation)
    report = svc.dispatch("project", "submission-readiness", {"project_id": "paper"})
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["paper_memory.validation"]["status"] == "block"
    assert checks["paper_memory.unresolved_gaps"]["status"] != "pass"
