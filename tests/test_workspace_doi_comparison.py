"""Offline provenance contract for one user-requested DOI comparison."""

import pytest

from research_hub.search.crossref import CrossrefBackend
from research_hub.search.openalex import OpenAlexBackend
from research_hub.workspace.service import WorkspaceService


@pytest.mark.parametrize("provider", ["crossref", "openalex"])
@pytest.mark.parametrize("reported", [None, "10.1000/one", "10.1000/other"])
def test_comparison_distinguishes_provider_doi_from_request(tmp_path, monkeypatch, provider, reported):
    service = WorkspaceService(tmp_path / "ws")
    service.workspace.create_project(id="study", title="Study")
    revision = service.workspace.project_revision("study")
    calls = []

    def crossref(self, doi):
        calls.append(("crossref", doi))
        if provider == "openalex":
            return None
        work = {"title": ["One"], "issued": {"date-parts": [[2024]]}}
        if reported:
            work["DOI"] = reported.upper()
        return self._parse_work(work)

    def openalex(self, doi):
        calls.append(("openalex", doi))
        work = {"title": "One", "publication_year": 2024}
        if reported:
            work["doi"] = f"https://doi.org/{reported}"
        return self._parse_work(work)

    monkeypatch.setattr(CrossrefBackend, "get_paper", crossref)
    monkeypatch.setattr(OpenAlexBackend, "get_paper", openalex)
    response = service.lookup_doi("study", doi="https://doi.org/10.1000/ONE")
    assert calls == [("crossref", "10.1000/one")] + (
        [("openalex", "10.1000/one")] if provider == "openalex" else []
    )
    assert response["found"] and response["provider"] == provider
    result = response["result"]
    assert result["doi"] == (reported or "10.1000/one")  # Legacy prefill semantics.
    assert result["provider_doi"] == reported
    assert result["identity_status"] == "unverified"
    assert service.workspace.project_revision("study") == revision
