"""Local human judgments with reproducible, version-bound selections."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

import pytest

from research_hub.workspace.core import WorkspaceError
from research_hub.workspace.server import WorkspaceServer
from research_hub.workspace.service import WorkspaceService
from research_hub.workspace.tasks import _LOCAL_HUMAN
from research_hub.workspace.text_intake import publication_supported

TEXT = "📈 本研究\r\n風險降低 30%。"
START = TEXT.index("風")
NOTE = "Signed direction and denominator were compared."


@pytest.fixture
def env(tmp_path):
    service = WorkspaceService(tmp_path)
    service.workspace.create_project(id="paper", title="Synthetic study")
    return service


def pair(service, **source_fields):
    ws = service.workspace
    source = ws.add_record("paper", kind="source", data={
        "title": "A", "locator": "Fixture A", "abstract": TEXT,
        "reading_scope": "abstract", **source_fields})
    return sample(ws, source)


def sample(ws, source):
    claim = ws.add_record("paper", kind="claim", data={
        "text": "Risk decreased", "source_ids": [source["id"]]})
    return dict(project_id="paper", claim_id=claim["id"], source_id=source["id"],
                previous_id=None, expected_revision=ws.project_revision("paper"),
                verdict="supported", locator="Abstract, paragraph 1", rationale=NOTE,
                start=START, end=len(TEXT))


def save(service, payload, **update):
    return service.dispatch("project", "claim-review", {**payload, **update}, proof=_LOCAL_HUMAN)


def view(service):
    return service.dispatch("project", "web-show", {"project_id": "paper"})["claim_reviews"]


def test_separate_from_library_claim_approval_and_task_inputs(env):
    data = pair(env)
    ws = env.workspace
    before = ws.records("paper")
    assert view(env) == []
    assert save(env, data)["ok"]
    result, = view(env)
    assert result["current"] and result["start"] == START and result["end"] == len(TEXT)
    assert result["verdict"] == "supported" and result["rationale"] == NOTE
    assert TEXT not in json.dumps(result, ensure_ascii=False)
    assert ws.records("paper") == before
    assert before[-1]["data"]["verification_status"] == "unverified"
    assert before[0]["data"]["identity_status"] == "unverified"
    assert NOTE not in json.dumps(env.dispatch("project", "show", {"project_id": "paper"}))
    with pytest.raises(WorkspaceError):
        ws.add_record("paper", kind="claim_review", data=data)


@pytest.mark.parametrize("verdict", ["partial", "contradicted", "insufficient"])
def test_conflicting_save_then_new_assessment(env, verdict):
    data = pair(env)
    save(env, data)
    original, = view(env)
    with pytest.raises(WorkspaceError) as exc:
        save(env, data, verdict=verdict)
    assert exc.value.code == "revision_conflict"
    save(env, data, previous_id=original["id"], verdict=verdict)
    latest, = view(env)
    assert latest["verdict"] == verdict and latest["id"] != original["id"]
    with env.workspace.db() as db:
        assert db.execute("SELECT COUNT(*) FROM claim_reviews").fetchone()[0] == 2


def test_concurrent_reviews_cannot_overwrite(env):
    data = pair(env)

    def write():
        try:
            return save(env, data)["ok"]
        except WorkspaceError as e:
            return e.code

    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(lambda _: write(), range(2))) == {True, "revision_conflict"}


@pytest.mark.parametrize("bad", [
    {"start": True}, {"start": -1}, {"end": len(TEXT)+1}, {"start": 1, "end": 2},
    {"end": None}, {"locator": ""}, {"rationale": "  "}, {"rationale": "x"*601},
    {"verdict": "verified"}, {"verdict": []}, {"claim_id": "unknown"},
    {"expected_revision": None}, {"expected_revision": "x"}, {"apply": True},
    {"identity_status": "verified"}, {"previous_id": "old"}, {"start": None, "end": None},
])
def test_invalid_decision_does_not_leave_a_review(env, bad):
    data = pair(env)
    with pytest.raises(WorkspaceError):
        save(env, data, **bad)
    assert view(env) == []


def test_reject_unlinked_source_and_wrong_project(env):
    other = pair(env)
    data = pair(env)
    env.workspace.create_project(id="other", title="Other")
    with pytest.raises(WorkspaceError):
        save(env, data, source_id=other["source_id"])
    with pytest.raises(WorkspaceError):
        save(env, data, project_id="other", expected_revision=env.workspace.project_revision("other"))
    assert not view(env)


def test_metadata_allows_only_insufficient_without_text(env):
    data = pair(env, abstract="", summary=TEXT, reading_scope="metadata-only")
    with pytest.raises(WorkspaceError):
        save(env, data)
    save(env, data, verdict="insufficient", start=None, end=None, locator="")
    result, = view(env)
    assert "start" not in result and result["verdict"] == "insufficient"


def test_curation_preserves_unrelated_edits_and_marks_doi_change_stale(env):
    data = pair(env)
    save(env, data)
    for fields, current in [({"tags": ["local"]}, True), ({"doi": "10.1234/new"}, False)]:
        env.workspace.add_record("paper", kind="source_curation",
                                 data={"source_id": data["source_id"], **fields})
        assert view(env)[0]["current"] is current
    with pytest.raises(WorkspaceError) as exc:
        save(env, data, previous_id=view(env)[0]["id"])
    assert exc.value.code == "revision_conflict"


@pytest.mark.skipif(not publication_supported(), reason="Native file-backed text intake required")
def test_changed_saved_bytes_stale_without_persisting_a_copy(env):
    ws = env.workspace
    saved = env.dispatch("project", "source_text", dict(project_id="paper",
        intake_request={"version": 1, "workspace_instance_id": ws.preparation_namespace(),
                        "key": str(uuid.uuid4())}, title="Synthetic original", reading_scope="abstract",
        input_kind="file", format="txt", content_base64=base64.b64encode(TEXT.encode()).decode()))
    data = sample(ws, saved["record"])
    save(env, data)
    entry, = view(env)
    assert entry["current"]
    with ws.db() as db:
        assert TEXT[START:] not in db.execute("SELECT body FROM claim_reviews").fetchone()[0]
    (ws.root / saved["artifact"]["path"]).write_text("Changed", encoding="utf8")
    assert view(env)[0]["current"] is False
    with pytest.raises(WorkspaceError):
        save(env, data, previous_id=entry["id"])


def test_web_route_requires_local_confirmation_and_returns_conflict(env):
    data = pair(env)
    with pytest.raises(WorkspaceError) as err:
        env.dispatch("project", "claim-review", data)
    assert err.value.code == "human_required"
    with WorkspaceServer(env.workspace.root, human=True, port=0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}/api/v1/projects/paper"
            headers = {"Content-Type": "application/json", "X-CSRF-Token": server.csrf}

            def submit():
                req = Request(base+"/claim-review", data=json.dumps(data).encode(), headers=headers)
                with urlopen(req, timeout=5) as response:
                    return json.load(response)
            with pytest.raises(HTTPError) as exc:
                submit()
            assert exc.value.code == 403
            headers["X-Human-Token"] = server.human
            assert submit()["ok"]
            with urlopen(base, timeout=5) as response:
                assert json.load(response)["claim_reviews"][0]["current"]
            with pytest.raises(HTTPError) as exc:
                submit()
            assert exc.value.code == 409
        finally:
            server.shutdown()
            thread.join()


def test_stale_sibling_does_not_hide_current_contradictory_passage(env):
    ws = env.workspace
    a, b = pair(env), pair(env)
    claim = ws.add_record("paper", kind="claim", data={
        "text": "Risk increased", "source_ids": [a["source_id"], b["source_id"]]})
    ws.add_record("paper", kind="source_curation", data={"source_id": b["source_id"], "archived": True})
    save(env, a, claim_id=claim["id"], verdict="contradicted", expected_revision=ws.project_revision("paper"))
    snap = env.dispatch("project", "web-show", {"project_id": "paper"})
    assert claim["id"] in snap["stale_impact"]["stale_claim_ids"]
    assert snap["claim_reviews"][0]["current"] is True
    assert snap["claim_reviews"][0]["verdict"] == "contradicted"


def test_unchanged_active_flag_preserves_review_but_venue_change_invalidates(env):
    data = pair(env)
    save(env, data)
    env.workspace.add_record("paper", kind="source_curation",
                             data={"source_id": data["source_id"], "archived": False, "tags": ["read"]})
    assert view(env)[0]["current"]
    env.workspace.add_record("paper", kind="source_curation",
                             data={"source_id": data["source_id"], "venue": "Corrected venue"})
    assert not view(env)[0]["current"]


def test_blob_review_uses_saved_bytes_and_keeps_notes_out_of_mcp_and_tasks(env):
    from research_hub import mcp_server
    from research_hub.workspace._sqlite_server import SQLiteWorkspaceService
    from tests._mcp_helpers import _get_mcp_tool
    ws = env.workspace
    service = SQLiteWorkspaceService(ws.root)
    saved = service.dispatch("project", "source_text", dict(project_id="paper",
        intake_request={"version": 1, "workspace_instance_id": ws.preparation_namespace(),
                        "key": str(uuid.uuid4())}, title="SQLite synthetic", reading_scope="abstract",
        input_kind="file", format="md", content_base64=base64.b64encode(TEXT.encode()).decode()))
    data = sample(ws, saved["record"])
    save(service, data)
    assert view(service)[0]["current"]
    task = service.tasks.create("paper", operation="frame", mode="handoff")
    assert NOTE not in json.dumps(task)
    tool = _get_mcp_tool(mcp_server.mcp, "workspace_inspect")
    inspect = getattr(tool, "fn", tool)
    snapshot = inspect(root=str(ws.root), operation="show", data={"project_id": "paper"})
    assert snapshot["ok"] and NOTE not in json.dumps(snapshot)
    for operation in ("claim-review", "web-show"):
        assert not inspect(root=str(ws.root), operation=operation, data=data)["ok"]


def test_exclusion_or_archive_prevents_new_assessments(env):
    data = pair(env)
    env.workspace.add_record("paper", kind="screening", data={
        "source_id": data["source_id"], "decision": "exclude", "rationale": "Wrong population."})
    with pytest.raises(WorkspaceError) as exc:
        save(env, data, expected_revision=env.workspace.project_revision("paper"))
    assert exc.value.code == "stale_input"
    assert not view(env)
