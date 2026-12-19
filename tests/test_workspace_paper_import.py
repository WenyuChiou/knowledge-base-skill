"""A selected skill handoff is previewed locally before creating a project .paper/."""
import base64
import hashlib
import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
import yaml

from research_hub.workspace.server import WorkspaceServer
from research_hub.workspace.service import WorkspaceService, call_workspace


def encoded(name, data):
    return {"name": name, "content": base64.b64encode(data).decode()}


BIB = b"@article{test, title={Selected title}}\r\n"
SHA = hashlib.sha256(BIB).hexdigest()
CLAIMS = f"""# Retain this note.
claims:
- id: C1
  status: draft
  text: Source title
  evidence_artifacts: [study.bib]
  artifact_digests: {{study.bib: {SHA}}}
- id: C2
  status: gap
  text: Need data
  gap_reason: Check the original study
""".encode()


@pytest.fixture()
def project(tmp_path):
    svc = WorkspaceService(tmp_path)
    for pid in ("first", "other"):
        svc.workspace.create_project(id=pid, title="Study")
    files = [encoded("example-paper-memory-claims.yml", CLAIMS),
             encoded("example-paper-memory-figures.yml", b"figures: []\n"),
             encoded("study.bib", BIB)]
    payload = {"workspace_instance_id": svc.workspace.preparation_namespace(), "files": files}

    def send(token=None, pid="first", **kw):
        data = {**payload, "project_id": pid, **kw}
        if token is not None:
            data["preview_id"] = token
        operation = "paper-import-apply" if token is not None else "paper-import-preview"
        return call_workspace(tmp_path, "project", operation, data, _service=svc)
    return svc, payload, send, svc.workspace.project_dir("first") / ".paper"


def test_preview_apply_reopen_and_check_original_bytes(project):
    svc, payload, send, dest = project
    preview = send()
    assert preview["ok"] and preview["total"] == 2 and preview["gaps"] == 1
    assert preview["first_gap"] == "Need data" and not dest.exists()
    assert str(svc.workspace.root) not in json.dumps(preview)
    assert send(preview["preview_id"])["ok"]
    assert not (svc.workspace.root / "study.bib").exists()
    assert (dest / "originals/example-paper-memory-claims.yml").read_bytes() == CLAIMS
    ref = ".research/projects/first/.paper/evidence/study.bib"
    assert (svc.workspace.root / ref).read_bytes() == BIB
    claim = yaml.safe_load((dest / "claims.yml").read_bytes())["claims"][0]
    assert claim["evidence_artifacts"] == [ref] and claim["artifact_digests"] == {ref: SHA}
    reopened = WorkspaceService(svc.workspace.root)
    detail = reopened.dispatch("project", "web-paper-memory", {"project_id": "first"})
    assert detail["total"] == 2 and detail["rows"][0]["id"] == "C2"
    assert not reopened.workspace.records("first")
    def checks():
        return {c["id"]: c["status"] for c in reopened.dispatch(
            "project", "submission-readiness", {"project_id": "first"})["checks"]}
    assert checks()["paper_memory.validation"] == "pass"
    assert checks()["paper_memory.unresolved_gaps"] == "block"
    (svc.workspace.root / ref).write_bytes(b"replacement")
    assert checks()["paper_memory.validation"] == "block"
    assert not send(preview["preview_id"])["ok"]
    assert (svc.workspace.root / ref).read_bytes() == b"replacement"


def test_confirm_matches_preview_workspace_project_and_content(project):
    svc, payload, send, dest = project
    token = send()["preview_id"]
    assert not send(token, pid="other")["ok"]
    assert not send(token, workspace_instance_id="other")["ok"]
    assert not send("")["ok"]
    assert not send(token, unknown="other")["ok"]
    files = payload["files"]
    prior = files[0]
    files[0] = encoded("claims.yml", CLAIMS.replace(b"Need data", b"Another question"))
    assert not send(token)["ok"] and not dest.exists()
    assert not (svc.workspace.project_dir("other") / ".paper").exists()
    files[0] = prior
    dest.mkdir()
    (dest / "notes.md").write_text("private")
    assert not send(token)["ok"] and not send()["ok"]
    assert list(dest.iterdir()) == [dest / "notes.md"]


@pytest.mark.parametrize("case", ["invalid", "duplicate", "alias", "extra", "traversal", "missing", "digest",
                                  "large", "repeated", "foreign", "wrong_figure", "type", "empty"])
def test_bad_selection_never_publishes_or_exposes_content(project, case):
    svc, payload, send, dest = project
    files = payload["files"]
    if case == "invalid":
        files[0] = encoded("claims.yml", b"claims: [PRIVATE")
    elif case == "duplicate":
        files[0] = encoded("claims.yml", CLAIMS + b"claims: []")
    elif case == "alias":
        files[0] = encoded("claims.yml", CLAIMS + b"test: &a [42]\nother: *a")
    elif case == "extra":
        files.append(encoded("other.bib", b"PRIVATE"))
    elif case == "traversal":
        files[2] = encoded("../study.bib", BIB)
    elif case == "missing":
        files.pop()
    elif case == "digest":
        files[2] = encoded("study.bib", b"PRIVATE")
    elif case == "large":
        files[2] = encoded("study.bib", b" " * 1048577)
    elif case == "repeated":
        files.append(files[0])
    elif case == "foreign":
        files[0] = encoded("claims.yml", CLAIMS.replace(b"study.bib", b"../other/study.bib"))
    elif case == "wrong_figure":
        files[1] = encoded("figures.yml", b"figures: [{id: F1, file: a.png, supports_claims: [C5]}]")
    elif case == "type":
        files[0]["content"] = []
    else:
        files.clear()
    result = send()
    assert not result["ok"] and result["code"] in ("paper_selection", "paper_invalid", "paper_links")
    assert "PRIVATE" not in str(result) and str(svc.workspace.root) not in str(result)
    assert not dest.exists()


@pytest.mark.parametrize("scope", ["root", "none", "implicit-root", "linked"])
def test_configured_scope_and_other_files_are_preserved(project, scope):
    svc, payload, send, dest = project
    other = svc.workspace.project_dir("other")
    if scope == "implicit-root":
        root = svc.workspace.root / ".paper"
        root.mkdir()
        (root / "claims.yml").write_bytes(CLAIMS)
    elif scope == "linked":
        try:
            dest.symlink_to(other, target_is_directory=True)
        except OSError:
            pytest.skip("requires symlinks")
    else:
        svc.workspace.configure_project("first", paper_dir_scope=scope)
    assert not send()["ok"]
    assert not (other / "claims.yml").exists()


def test_only_selected_inputs_and_no_partial_publication(project, monkeypatch):
    svc, payload, send, dest = project
    files = [encoded("claims.yml", b'claims: [{id: C2, text: Question, status: gap, gap_reason: Read}]')]
    preview = send(files=files)
    assert preview["ok"]
    import os
    def fail(*args, **kwargs):
        raise OSError("PRIVATE")
    monkeypatch.setattr(os, "rename", fail)
    failed = send(preview["preview_id"], files=files)
    assert not failed["ok"] and not dest.exists() and "PRIVATE" not in str(failed)
    assert not list(dest.parent.glob(".paper-import-*"))


def test_loopback_preview_explicit_apply_and_no_automatic_review(project):
    svc, payload, send, dest = project
    with WorkspaceServer(svc.workspace.root, port=0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def post(action, data):
                url = f"http://127.0.0.1:{server.server_port}/api/v1/projects/first/paper-import-{action}"
                req = Request(url, json.dumps(data).encode(), headers={
                    "Content-Type": "application/json", "X-CSRF-Token": server.csrf})
                with urlopen(req, timeout=10) as response:
                    return json.load(response)
            result = post("preview", payload)
            assert not dest.exists()
            with pytest.raises(HTTPError) as error:
                post("apply", payload)
            assert error.value.code == 400 and not dest.exists()
            assert post("apply", {**payload, "preview_id": result["preview_id"]})["ok"]
            url = f"http://127.0.0.1:{server.server_port}/api/v1/projects/first/paper-import-check"
            with urlopen(url, timeout=10) as response:
                assert json.load(response)["state"] == "match"
            with pytest.raises(HTTPError) as bad:
                urlopen(url + "?path=other", timeout=10)
            assert bad.value.code == 400
            assert not svc.workspace.records("first")
        finally:
            server.shutdown()
            thread.join(5)


def test_selected_attachments_get_version_pins_and_scoped_figure_paths(project):
    svc, payload, send, dest = project
    claims = b"claims: [{id: C1, status: draft, text: A, evidence_artifacts: [a.csv], figure_or_table: [F1]}]"
    figures = b"figures: [{id: F1, file: a.png, supports_claims: [C1], source_data: [a.csv]}]"
    files = [encoded("claims.yml", claims), encoded("figures.yml", figures),
             encoded("a.csv", b"q,2"), encoded("a.png", b"sample figure bytes")]
    result = send(files=files)
    assert result["ok"], result
    assert send(result["preview_id"], files=files)["ok"]
    display = yaml.safe_load((dest / "figures.yml").read_text())["figures"][0]
    assert display["file"] == ".research/projects/first/.paper/evidence/a.png"
    assert display["source_data"][0]["path"] == ".research/projects/first/.paper/evidence/a.csv"
    assert display["source_data"][0]["sha256"] == hashlib.sha256(b"q,2").hexdigest()
    assert (svc.workspace.root / display["file"]).read_bytes() == b"sample figure bytes"


def test_restart_or_scope_change_requires_new_preview(project):
    svc, payload, send, dest = project
    token = send()["preview_id"]
    result = call_workspace(svc.workspace.root, "project", "paper-import-apply",
                            {**payload, "project_id": "first", "preview_id": token})
    assert result["code"] == "revision_conflict"
    svc.workspace.configure_project("first", paper_dir_scope="none")
    assert not send(token)["ok"] and not dest.exists()


def test_unselected_run_in_figure_never_passes_preview(project):
    _, _, send, dest = project
    claims = b"claims: [{id: C1, status: draft, text: A, evidence_artifacts: [a.csv], figure_or_table: [F1]}]"
    figures = (b"figures: [{id: F1, file: a.png, supports_claims: [C1], "
               b"source_data: [a.csv], run_ids: [unobserved-run]}]")
    files = [encoded("claims.yml", claims), encoded("figures.yml", figures),
             encoded("a.csv", b"q,2"), encoded("a.png", b"sample figure bytes")]
    result = send(files=files)
    assert not result["ok"] and result["code"] == "paper_links" and not dest.exists()


def check_import(service, pid="first", **extra):
    return call_workspace(service.workspace.root, "project", "web-paper-import-check",
                          {"project_id": pid, **extra}, _service=service)


def test_check_import_compares_the_original_bytes_after_restart(project):
    svc, _, send, dest = project
    preview = send()
    assert check_import(svc) == {"ok": True, "state": "no_baseline", "files": []}
    assert not dest.exists()
    assert send(preview["preview_id"])["ok"]
    receipt = dest / "import-receipt.json"
    assert receipt.is_file()
    (dest / "unrelated.txt").write_bytes(b"PRIVATE")
    before = {p: p.read_bytes() for p in dest.rglob("*") if p.is_file()}
    check = check_import(WorkspaceService(svc.workspace.root))
    assert check["state"] == "match" and len(check["files"]) == 5
    for row in check["files"]:
        folder = {"original": "originals", "attachment": "evidence", "working": ""}[row["kind"]]
        expected = hashlib.sha256(before[dest / folder / row["name"]]).hexdigest()
        assert row["status"] == "match" and row["observed_sha256"] == row["expected_sha256"] == expected
        if row["kind"] != "working":
            assert preview["files"][row["name"]] == expected
    for private in ("Retain this note", "Source title", "Selected title", "unrelated", str(svc.workspace.root)):
        assert private not in json.dumps(check) and private not in receipt.read_text(encoding="utf-8")
    assert before == {p: p.read_bytes() for p in dest.rglob("*") if p.is_file()}
    assert not check_import(svc, path="unrelated.txt")["ok"]
    assert not svc.workspace.records("first")


@pytest.mark.parametrize("path", ["originals/example-paper-memory-claims.yml", "evidence/study.bib",
                                  "claims.yml", "figures.yml"])
def test_recheck_reports_replaced_and_missing_files_without_repair(project, path):
    svc, _, send, dest = project
    assert send(send()["preview_id"])["ok"]
    file = dest / path
    original = file.read_bytes()
    replacement = b"x" * len(original)
    file.write_bytes(replacement)
    result = check_import(svc)
    assert result["state"] == "changed" and file.read_bytes() == replacement
    [row] = [r for r in result["files"] if r["status"] != "match"]
    assert row["name"] == file.name and row["status"] == "changed"
    assert row["observed_sha256"] == hashlib.sha256(replacement).hexdigest()
    file.unlink()
    if path == "claims.yml":
        (dest / "figures.yml").unlink()
    missing = check_import(svc)
    assert missing["state"] == "changed" and not file.exists()
    [row] = [r for r in missing["files"] if r["name"] == file.name]
    assert row["status"] == "missing" and row["observed_sha256"] is None


def test_legacy_import_never_acquires_a_baseline_by_reading(project):
    svc, _, _, dest = project
    dest.mkdir()
    (dest / "claims.yml").write_bytes(CLAIMS)
    assert check_import(svc) == {"ok": True, "state": "no_baseline", "files": []}
    assert list(dest.iterdir()) == [dest / "claims.yml"]


def test_recheck_respects_authority_and_rejects_wrong_or_incomplete_receipts(project):
    svc, _, send, dest = project
    assert send(send()["preview_id"])["ok"]
    receipt = dest / "import-receipt.json"
    original = receipt.read_bytes()
    unavailable = {"ok": True, "state": "unavailable", "files": []}
    other = svc.workspace.project_dir("other") / ".paper"
    other.mkdir()
    (other / receipt.name).write_bytes(original)
    assert check_import(svc, "other") == unavailable
    for damaged in (b"{PRIVATE", b"{}", original.replace(b"study.bib", b"../out.bib")):
        receipt.write_bytes(damaged)
        assert check_import(svc) == unavailable
    receipt.write_bytes(original)
    root = svc.workspace.root / ".paper"
    root.mkdir()
    (root / "claims.yml").write_bytes(b"PRIVATE")
    assert check_import(svc) == unavailable
    svc.workspace.configure_project("first", paper_dir_scope="project")
    assert check_import(svc)["state"] == "match"
    for scope in ("root", "none"):
        svc.workspace.configure_project("first", paper_dir_scope=scope)
        assert check_import(svc) == unavailable


@pytest.mark.parametrize("link", ["symlink_to", "hardlink_to"])
def test_recheck_does_not_follow_linked_copies(project, link):
    svc, _, send, dest = project
    assert send(send()["preview_id"])["ok"]
    outside = svc.workspace.project_dir("other") / "other.bib"
    outside.write_bytes(BIB)
    copied = dest / "evidence/study.bib"
    copied.unlink()
    try:
        getattr(copied, link)(outside)
    except OSError:
        pytest.skip("File links unavailable")
    result = check_import(svc)
    assert result["state"] == "changed"
    [row] = [r for r in result["files"] if r["kind"] == "attachment"]
    assert row["status"] == "unavailable" and row["observed_sha256"] is None


def test_receipt_failure_keeps_the_import_unpublished(project, monkeypatch):
    from pathlib import Path

    _, _, send, dest = project
    preview = send()
    original = Path.write_text

    def fail_receipt(path, *args, **kwargs):
        if path.name == "import-receipt.json":
            raise OSError("PRIVATE")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_receipt)
    failed = send(preview["preview_id"])
    assert not failed["ok"] and "PRIVATE" not in str(failed)
    assert not dest.exists() and not list(dest.parent.glob(".paper-import-*"))


def test_same_basename_in_original_and_working_files_is_checked_separately(project):
    svc, _, send, dest = project
    files = [encoded("claims.yml", b"# note\nclaims: [{id: C1, status: gap, text: Ask, gap_reason: Read}]")]
    assert send(send(files=files)["preview_id"], files=files)["ok"]
    result = check_import(svc)
    assert result["state"] == "match" and len(result["files"]) == 2
    assert len({row["expected_sha256"] for row in result["files"]}) == 2
    (dest / "originals/claims.yml").unlink()
    statuses = {r["kind"]: r["status"] for r in check_import(svc)["files"]}
    assert statuses == {"original": "missing", "working": "match"}
