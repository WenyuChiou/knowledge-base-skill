"""Compare the saved file and the selected project before updating a registration."""
from hashlib import sha256

import pytest

from research_hub.workspace.core import WorkspaceError
from research_hub.workspace.service import WorkspaceService


@pytest.fixture
def manuscript(tmp_path):
    service = WorkspaceService(tmp_path)
    service.workspace.create_project(id="paper", title="Draft")
    path = tmp_path / "manuscript.docx"
    path.write_bytes(b"initial")
    original = service.workspace.register_artifact("paper", path=path.name, role="main_manuscript")
    return service, path, original


def test_snapshot_distinguishes_changed_from_unavailable_without_recording_new_bytes(manuscript):
    service, path, original = manuscript
    notes = path.with_name("notes.md")
    notes.write_text("notes")
    service.workspace.register_artifact("paper", path=notes.name, role="evidence")

    def snapshot():
        return service.dispatch("project", "web-show", {"project_id": "paper"})["artifacts"]

    main, evidence = snapshot()
    assert main["observed_sha256"] == original["sha256"]
    assert "observed_sha256" not in evidence
    path.write_bytes(b"changed")
    changed = snapshot()[0]
    assert not changed["current"]
    assert changed["observed_sha256"] == sha256(b"changed").hexdigest()
    assert changed["sha256"] == original["sha256"]
    path.unlink()
    missing = snapshot()[0]
    assert not missing["current"] and missing["observed_sha256"] is None
    assert "observed_sha256" not in service.workspace.snapshot("paper")["artifacts"][0]
    assert service.workspace.artifacts("paper", history=True)[0] == {**original, "current": False}


def test_checked_update_accepts_large_manuscript_and_keeps_file_intact(manuscript):
    service, path, original = manuscript
    content = b"x" * (4 * 1024 * 1024 + 1)
    path.write_bytes(content)
    checked = sha256(content).hexdigest()
    saved = service.dispatch("project", "register", {
        "project_id": "paper", "path": path.name, "role": "main_manuscript",
        "previous_main_id": original["id"], "observed_sha256": checked,
    })["artifact"]
    assert saved["id"] != original["id"] and saved["sha256"] == checked
    assert path.read_bytes() == content
    assert service.workspace.artifacts("paper") == [saved]


@pytest.mark.parametrize("conflict", ["file", "registration", "missing_version", "missing_id", "role"])
def test_checked_update_never_replaces_an_unreviewed_version(manuscript, conflict):
    service, path, original = manuscript
    path.write_bytes(b"checked")
    request = dict(path=path.name, role="main_manuscript", previous_main_id=original["id"],
                   observed_sha256=sha256(b"checked").hexdigest())
    if conflict == "file":
        path.write_bytes(b"later changes")
    elif conflict == "registration":
        other = path.with_name("new.md")
        other.write_text("another manuscript")
        service.workspace.register_artifact("paper", path=other.name, role="main_manuscript")
    elif conflict == "missing_version":
        del request["observed_sha256"]
    elif conflict == "missing_id":
        del request["previous_main_id"]
    else:
        request["role"] = "evidence"
    before = service.workspace.artifacts("paper", history=True)
    with pytest.raises(WorkspaceError) as failure:
        service.workspace.register_artifact("paper", **request)
    assert failure.value.code == {"file": "stale_input", "registration": "revision_conflict"}.get(conflict, "invalid_request")
    assert service.workspace.artifacts("paper", history=True) == before
