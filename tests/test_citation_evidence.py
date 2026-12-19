"""Local citation checks must preserve the quoted result and its provenance."""

import pytest

from research_hub.citation_verifier import (
    _check_quote_against_sources,
    _render_obsidian_usage_block,
    verify_manuscript_citations,
)


@pytest.mark.parametrize(("quote", "source", "expected"), [
    ("洪水風險顯著降低", "研究指出洪水風險顯著降低。", True),
    ("洪水增加 30%", "洪水降低 30%", False),
    ("There was a significant effect on flood risk.", "There was not a significant effect on flood risk.", False),
    ("The effect increased by 15% after the intervention.", "The effect increased by 75% after the intervention.", False),
    ("p < 0.05", "p > 0.05", False),
    ("5%", "15%", False),
    ("5%", "−5%", False),
    ("significant effect", "insignificant effect", False),
    ("café flood depth", "The cafe\u0301\nflood   depth changed.", True),
    ("24% across coastal gauges", "Reduced error by 24% across coastal gauges.", True),
    ("24% across coastal gauges", "coastal gauges", False),
])
def test_local_quotation_preserves_the_result(quote, source, expected):
    assert _check_quote_against_sources(quote, [source]) is expected


def _audit(tmp_path, quote):
    ms = tmp_path / "paper.md"
    ms.write_text(
        "# Results\n\nFlood risk changed (Smith, 2023).\n\n# References\n\n"
        "[1] Smith, J. (2023). Urban flood models. Journal of Hydrology. 10.1000/urban\n",
        encoding="utf-8",
    )
    return verify_manuscript_citations(
        tmp_path, manuscript=ms, zotero_mode="off",
        enrichment={"assessments": [
            {"occurrence_id": "occ-1", "verdict": "supported", "evidence_quote": quote},
        ]},
    )


def test_prior_sync_is_not_independent_evidence(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    quote = "Flood exposure fell by seventy percent"
    note = raw / "smith.md"
    block = _render_obsidian_usage_block("older-paper", [{"evidence_quote": quote}])
    content = f"---\ndoi: 10.1000/urban\n---\nIndependent note.\n{block}\n其他地區風險降低。"
    note.write_text(content, encoding="utf-8")
    report = _audit(tmp_path, quote)
    assert report["occurrences"][0]["quote_verified"] is False
    assert report["summary"]["nuance_needed"] == report["summary"]["quote_warnings"] == 1
    assert _audit(tmp_path, "其他地區風險降低")["occurrences"][0]["quote_verified"] is True
    assert note.read_text(encoding="utf-8") == content


def test_same_title_conflicting_doi_cannot_verify_quote(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    (sources / "smith.md").write_text(
        "---\ntitle: Urban flood models\nyear: 2023\ndoi: 10.1000/other\n---\nResult from another paper.",
        encoding="utf-8",
    )
    result = _audit(tmp_path, "Result from another paper.")
    assert result["occurrences"][0]["quote_verified"] is None
    assert result["summary"]["unverified_no_fulltext"] == 1
    assert result["summary"]["supported"] == 0


def test_no_text_for_supplied_quote_is_unknown(tmp_path):
    result = _audit(tmp_path, "An inaccessible passage")
    assert result["occurrences"][0]["quote_verified"] is None
    assert result["summary"]["unverified_no_fulltext"] == 1
    assert result["summary"]["quote_warnings"] == 1


def test_author_year_ambiguity_does_not_select_first_paper(tmp_path):
    ms = tmp_path / "paper.md"
    ms.write_text(
        "Flood risk changed (Smith, 2023).\n\n# References\n\n"
        "[1] Smith, J. (2023). Urban flood models. Hydrology. 10.1000/urban\n"
        "[2] Smith, J. (2023). Rural flood impacts. Science. 10.1000/rural\n",
        encoding="utf-8",
    )
    result = verify_manuscript_citations(tmp_path, manuscript=ms, zotero_mode="off")
    assert result["occurrences"][0]["ref_id"] is None
    assert result["summary"]["cited_not_in_references"] == 1
    assert any("Ambiguous" in w for w in result["warnings"])


def test_stale_assessment_cannot_override_conflicting_doi(tmp_path):
    _audit(tmp_path, "Sample")
    result = verify_manuscript_citations(
        tmp_path, manuscript="paper.md", zotero_mode="off",
        enrichment={"assessments": [
            {"occurrence_id": "occ-1", "doi": "10.1000/other", "verdict": "supported"},
        ]},
    )
    assert result["summary"]["supported"] == 0
    assert result["summary"]["unverified_no_fulltext"] == 1
    assert any("conflicting" in w for w in result["warnings"])


@pytest.mark.parametrize(("quote", "source"), [
    ("5%", ".5%"), ("5%", "− 5%"), (".05", "2.05"), ("05", "0.05"),
])
def test_partial_decimal_or_signed_number_is_not_a_match(quote, source):
    assert not _check_quote_against_sources(quote, [source])


def test_synced_header_does_not_turn_missing_text_into_a_mismatch(tmp_path):
    from research_hub.citation_verifier import sync_manuscript_citations

    raw = tmp_path / "raw"
    raw.mkdir()
    quote = "The estimates are uncertain."
    assert _audit(tmp_path, quote)["summary"]["unverified_no_fulltext"] == 1
    kwargs = dict(
        manuscript="paper.md", zotero_mode="off", offline_trust_identifiers=True,
        apply=True, enrichment={"assessments": [
            {"occurrence_id": "occ-1", "verdict": "supported", "evidence_quote": quote},
        ]},
    )
    assert sync_manuscript_citations(tmp_path, **kwargs)["ok"]
    note, = raw.rglob("*.md")
    before = note.read_bytes()
    assert _audit(tmp_path, quote)["summary"]["unverified_no_fulltext"] == 1
    assert sync_manuscript_citations(tmp_path, **kwargs)["ok"]
    assert before == note.read_bytes()
    with note.open("a", encoding="utf-8") as handle:
        handle.write(f"\n## Source excerpt\n{quote}\n")
    assert _audit(tmp_path, quote)["occurrences"][0]["quote_verified"] is True


def test_version_conflict_beats_equal_doi():
    from research_hub.citation_verifier import _ref_matches_record

    ref = {"arxiv_id": "2501.12345v1", "doi": "10.1000/example"}
    assert not _ref_matches_record(ref, {**ref, "arxiv_id": "2501.12345v2"})
    assert _ref_matches_record(ref, {"doi": ref["doi"], "url": "https://example.org/2025.6789"})


@pytest.mark.parametrize("field", ["ref_key", "ref_id", "cite_key"])
def test_positional_match_cannot_override_another_reference(tmp_path, field):
    _audit(tmp_path, "Sample")
    result = verify_manuscript_citations(
        tmp_path, manuscript="paper.md", zotero_mode="off",
        enrichment={"assessments": [
            {"occurrence_id": "occ-1", field: "other2024", "verdict": "supported"},
        ]},
    )
    assert result["summary"]["supported"] == 0
    assert result["summary"]["unverified_no_fulltext"] == 1


def test_preserve_author_year_suffix_and_distinct_numbered_works(tmp_path):
    ms = tmp_path / "paper.md"
    ms.write_text(
        "Flood risk changed (Smith, 2023b).\n\n# References\n\n"
        "[1] Smith, J. (2023a). Urban flood models. Hydrology.\n"
        "[2] Smith, J. (2023c). Urban flood models in Europe. Science.\n",
        encoding="utf-8",
    )
    result = verify_manuscript_citations(tmp_path, manuscript=ms, zotero_mode="off")
    assert len(result["references"]) == 2
    assert result["occurrences"][0]["ref_id"] is None
    ms.write_text(ms.read_text(encoding="utf-8").replace("2023c", "2023b"), encoding="utf-8")
    result = verify_manuscript_citations(tmp_path, manuscript=ms, zotero_mode="off")
    assert result["occurrences"][0]["ref_id"] == "ref-2"
