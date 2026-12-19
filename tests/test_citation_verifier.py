"""Unit tests for manuscript citation extraction, verification, and 4-mode sync."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest
import yaml

from research_hub import mcp_server
from research_hub.citation_verifier import (
    CITATION_CATEGORIES,
    ZOTERO_BACKUP_REMINDER,
    classify_citation_role,
    cli_sync_citations,
    cli_verify_citations,
    detect_citation_backends,
    extract_manuscript_citations,
    sync_manuscript_citations,
    verify_manuscript_citations,
)
from research_hub.cli import build_parser
from research_hub.cli_entry import main as cli_main
from tests._mcp_helpers import _get_mcp_tool


class FakeZotero:
    """In-memory Zotero mock supporting both DualClient-like and pyzotero-like calls."""

    def __init__(self, *, items=None, children=None, collections=None, api_key="test-key", user_id="99999"):
        self.api_key = api_key
        self.user_id = user_id
        self.items_db: list[dict] = list(items or [])
        self.children_db: dict[str, list[dict]] = dict(children or {})
        self.collections_db: list[dict] = list(collections or [])
        self.created_items: list[dict] = []
        self.created_notes: list[dict] = []
        self.updated_items: list[dict] = []
        self.deleted_keys: list[str] = []
        self._counter = 100

    def _next_key(self, prefix: str = "K") -> str:
        self._counter += 1
        return f"{prefix}{self._counter}"

    def get_collections(self):
        return list(self.collections_db)

    def create_collection(self, name: str, parent_key=False):
        key = self._next_key("COL")
        self.collections_db.append({
            "key": key,
            "data": {"key": key, "name": name, "parentCollection": parent_key},
        })
        return {"successful": {"0": {"key": key}}}

    def items(self, limit=100, start=0, tag=None, q=None):
        if start > 0:
            return []
        res = list(self.items_db)
        if tag:
            res = [
                it for it in res
                if any(t.get("tag") == tag for t in (it.get("data", {}).get("tags") or []))
            ]
        if q:
            ql = q.lower()
            res = [
                it for it in res
                if ql in str(it.get("data", {}).get("title") or "").lower()
                or ql in str(it.get("data", {}).get("DOI") or "").lower()
            ]
        return res[:limit]

    def search(self, query, limit=25):
        return self.items(limit=limit, q=query)

    def search_by_tag(self, tag, limit=50):
        return self.items(limit=limit, tag=tag)

    def get_children(self, key: str):
        return list(self.children_db.get(key, []))

    def get_template(self, item_type="journalArticle"):
        return {
            "itemType": item_type,
            "title": "",
            "creators": [],
            "publicationTitle": "",
            "date": "",
            "DOI": "",
            "url": "",
            "tags": [],
            "collections": [],
        }

    def create_item(self, item_data: dict):
        key = self._next_key("ITM")
        rec = {"key": key, "data": {**item_data, "key": key}}
        self.items_db.append(rec)
        self.created_items.append(rec)
        return {"successful": {"0": {"key": key}}}

    def create_note(self, parent_key: str, title: str, content: str, tags=None):
        key = self._next_key("NOTE")
        rec = {
            "key": key,
            "data": {
                "key": key,
                "itemType": "note",
                "parentItem": parent_key,
                "note": content,
                "tags": [{"tag": t} for t in (tags or [])],
            },
        }
        self.children_db.setdefault(parent_key, []).append(rec)
        self.created_notes.append(rec)
        return {"successful": {"0": {"key": key}}}

    def update_item(self, data: dict):
        key = data.get("key")
        self.updated_items.append(dict(data))
        for it in self.items_db:
            if it.get("key") == key:
                it["data"] = dict(data)
                return {"ok": True}
        for ch_list in self.children_db.values():
            for ch in ch_list:
                if ch.get("key") == key:
                    ch["data"] = dict(data)
                    return {"ok": True}
        return {"ok": True}

    def item(self, key: str):
        for it in self.items_db:
            if it.get("key") == key:
                return it
        for ch_list in self.children_db.values():
            for ch in ch_list:
                if ch.get("key") == key:
                    return ch
        raise KeyError(key)

    def add_tags(self, key: str, new_tags: list[str]):
        it = self.item(key)
        existing = [t.get("tag") for t in it["data"].get("tags", [])]
        for t in new_tags:
            if t not in existing:
                it["data"].setdefault("tags", []).append({"tag": t})
        self.updated_items.append(dict(it["data"]))

    def remove_tags(self, key: str, tags_to_remove: list[str]):
        it = self.item(key)
        rm = set(tags_to_remove)
        it["data"]["tags"] = [t for t in it["data"].get("tags", []) if t.get("tag") not in rm]
        self.updated_items.append(dict(it["data"]))

    def move_to_collection(self, item_key: str, collection_key: str):
        it = self.item(item_key)
        colls = it["data"].setdefault("collections", [])
        if collection_key not in colls:
            colls.append(collection_key)
        self.updated_items.append(dict(it["data"]))

    def delete_item(self, item_or_key):
        key = item_or_key.get("key") if isinstance(item_or_key, dict) else item_or_key
        self.deleted_keys.append(key)
        for pkey, ch_list in self.children_db.items():
            self.children_db[pkey] = [c for c in ch_list if c.get("key") != key]


def _make_docx(path: Path, paragraphs_xml: str) -> None:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs_xml}</w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)


# ---------------------------------------------------------------------------
# 1. 4-Mode Backend Detection & Strict Isolation
# ---------------------------------------------------------------------------

def test_detect_backends_4mode_and_strict_obsidian_isolation(tmp_path, monkeypatch):
    proj = tmp_path / "standalone_paper"
    proj.mkdir()

    # Ensure global config / env never leaks into standalone project
    monkeypatch.delenv("ZOTERO_API_KEY", raising=False)
    monkeypatch.delenv("ZOTERO_LIBRARY_ID", raising=False)
    monkeypatch.delenv("RESEARCH_HUB_NO_ZOTERO", raising=False)
    monkeypatch.setattr(
        "research_hub.zotero.client._load_credentials",
        lambda: (None, None, "user"),
    )

    global_vault = tmp_path / "global_vault"
    (global_vault / "raw").mkdir(parents=True)
    cfg = SimpleNamespace(raw=global_vault / "raw", research_hub_dir=global_vault / ".research_hub", no_zotero=False)

    # Auto mode in standalone dir: both degrade cleanly without falling back to global_vault
    res = detect_citation_backends(proj, zotero_mode="auto", obsidian_mode="auto", cfg=cfg)
    assert res.ok is True
    assert res.zotero.available is False
    assert res.zotero.reason == "not_configured"
    assert res.obsidian.available is False
    assert res.obsidian.vault_root is None

    # Require obsidian fails cleanly in standalone dir
    req_obs = detect_citation_backends(proj, zotero_mode="off", obsidian_mode="require", cfg=cfg)
    assert req_obs.ok is False
    assert "Obsidian" in req_obs.error

    # Require zotero fails cleanly when missing credentials
    req_zot = detect_citation_backends(proj, zotero_mode="require", obsidian_mode="off", cfg=cfg)
    assert req_zot.ok is False
    assert "Zotero" in req_zot.error

    # RESEARCH_HUB_NO_ZOTERO disables Zotero in auto mode
    monkeypatch.setenv("RESEARCH_HUB_NO_ZOTERO", "1")
    disabled_res = detect_citation_backends(proj, zotero_mode="auto", obsidian_mode="off")
    assert disabled_res.ok is True
    assert disabled_res.zotero.available is False
    assert disabled_res.zotero.reason == "disabled"

    # Explicit --obsidian-vault activates Obsidian cleanly
    explicit = detect_citation_backends(proj, zotero_mode="off", obsidian_mode="require", obsidian_vault=global_vault)
    assert explicit.ok is True
    assert explicit.obsidian.available is True
    assert explicit.obsidian.vault_root == global_vault.resolve()

    # Local raw/ activates Obsidian
    (proj / "raw").mkdir()
    local_obs = detect_citation_backends(proj, zotero_mode="off", obsidian_mode="auto")
    assert local_obs.ok is True
    assert local_obs.obsidian.available is True
    assert local_obs.obsidian.vault_root == proj.resolve()


def test_detect_backends_zotero_credentials_and_missing_credential_never_raised(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.delenv("RESEARCH_HUB_NO_ZOTERO", raising=False)

    def _boom():
        raise RuntimeError("broken keyring")

    monkeypatch.setattr("research_hub.zotero.client._load_credentials", _boom)
    res = detect_citation_backends(proj, zotero_mode="auto", obsidian_mode="off")
    assert res.ok is True
    assert res.zotero.available is False

    # With credentials + mocked ZoteroDualClient
    monkeypatch.setattr("research_hub.zotero.client._load_credentials", lambda: ("k123", "u456", "user"))
    monkeypatch.setattr("research_hub.zotero.client.ZoteroDualClient", lambda *a, **kw: FakeZotero())
    res_ok = detect_citation_backends(proj, zotero_mode="require", obsidian_mode="off")
    assert res_ok.ok is True
    assert res_ok.zotero.available is True
    assert res_ok.zotero.write_capable is True


# ---------------------------------------------------------------------------
# 2. Manuscript & Bibliography Extraction
# ---------------------------------------------------------------------------

def test_extract_markdown_author_year_pandoc_numeric_and_bidirectional(tmp_path):
    ms = tmp_path / "paper.md"
    ms.write_text(
        "# Introduction\n\n"
        "Urban flooding has increased (Smith, 2023; Chen & Lin, 2024, p. 7). "
        "Smith et al. (2023) proposed a coupled model. "
        "Additional datasets [@doe2022] and benchmarks [1, 3-4] confirm this. "
        "Unreferenced claim (Ghost, 2025) appears here.\n\n"
        "# Methods\n\n"
        "We adopt the hydrologic model from [2].\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Urban flood models. Journal of Hydrology. https://doi.org/10.1016/j.jhydrol.2023.01\n"
        "[2] Chen, W., & Lin, Y. (2024). Coupled risk analysis. Water Resources Research. arXiv:2401.12345\n"
        "[3] Doe, A. (2022). Benchmark flood datasets. Earth System Science Data. 10.5194/essd-2022-1\n"
        "[4] Lee, K. (2021). Sensitivity testing. Hydrology Letters. 10.1000/lee-2021\n"
        "[5] Unused, P. (2020). Never cited paper. Archive Journal. 10.1000/unused-2020\n",
        encoding="utf-8",
    )
    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@article{doe2022,\n"
        "  title = {Benchmark flood datasets},\n"
        "  author = {Doe, Alice},\n"
        "  year = {2022},\n"
        "  journal = {Earth System Science Data},\n"
        "  doi = {10.5194/essd-2022-1}\n"
        "}\n",
        encoding="utf-8",
    )

    ext = extract_manuscript_citations(ms)
    assert ext["ok"] is True
    assert ext["format"] == "md"
    sections = {o["manuscript_section"] for o in ext["occurrences"]}
    assert {"Introduction", "Methods"} <= sections

    # Bidirectional checks
    missing_raw = [c["raw_citation"] for c in ext["cited_not_in_references"]]
    assert any("Ghost, 2025" in r for r in missing_raw)
    uncited_titles = [u["title"] for u in ext["uncited_references"]]
    assert any("Never cited paper" in t for t in uncited_titles)

    # Check numeric expansion [1, 3-4] -> refs 1, 3, 4 are all cited
    uncited_nums = {u["ref_number"] for u in ext["uncited_references"]}
    assert uncited_nums == {5}


def test_extract_tex_and_docx_skips_tracked_deletions(tmp_path):
    tex = tmp_path / "draft.tex"
    tex.write_text(
        "\\section{Introduction}\n"
        "Prior work \\citep{smith2023} and \\citet{chen2024} showed progress.\n"
        "\\subsection{Methods}\n"
        "We follow \\parencite{smith2023} and \\textcite{chen2024}.\n"
        "\\bibliography{sources}\n",
        encoding="utf-8",
    )
    (tmp_path / "sources.bib").write_text(
        "@article{smith2023, title={Flood Paper}, author={Smith, John}, year={2023}, doi={10.1000/smith23}}\n"
        "@article{chen2024, title={Risk Paper}, author={Chen, Wei}, year={2024}, doi={10.1000/chen24}}\n",
        encoding="utf-8",
    )
    ext_tex = extract_manuscript_citations(tex)
    assert ext_tex["ok"] is True
    assert len(ext_tex["occurrences"]) == 4
    assert ext_tex["cited_not_in_references"] == []
    assert ext_tex["uncited_references"] == []

    # .docx with <w:del> tracked deletion
    docx = tmp_path / "manuscript.docx"
    paragraphs = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Results</w:t></w:r></w:p>'
        '<w:p>'
        '<w:r><w:t>Our model agrees with </w:t></w:r>'
        '<w:del><w:r><w:delText>(DeletedAuthor, 2018)</w:delText></w:r></w:del>'
        '<w:r><w:t>(KeptAuthor, 2023).</w:t></w:r>'
        '</w:p>'
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>參考文獻</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>KeptAuthor, A. (2023). Kept study. Test Journal. 10.1000/kept-2023</w:t></w:r></w:p>'
    )
    _make_docx(docx, paragraphs)
    ext_docx = extract_manuscript_citations(docx)
    assert ext_docx["ok"] is True
    raw_cites = [o["raw_citation"] for o in ext_docx["occurrences"]]
    assert any("KeptAuthor" in c for c in raw_cites)
    assert not any("DeletedAuthor" in c for c in raw_cites)
    assert ext_docx["occurrences"][0]["manuscript_section"] == "Results"


# ---------------------------------------------------------------------------
# 3. 6-Category Role Classification & Quote Anti-Hallucination
# ---------------------------------------------------------------------------

def test_role_classification_all_six_categories():
    cases = [
        ("Flood risk has grown rapidly in coastal cities (Smith, 2023).", "Introduction", "background_framing"),
        ("Protection motivation theory predicts adaptive behavior (Rogers, 1983).", "Theory", "theory_mechanism"),
        ("We implemented the hydrological model using SWAT (Arnold, 2012).", "Methods", "methodology_model"),
        ("Precipitation observations were obtained from the ERA5 dataset (Hersbach, 2020).", "Data", "data_benchmark"),
        ("Our accuracy is consistent with prior findings reported that CNN outperforms (Lee, 2022).", "Results", "empirical_comparison"),
        ("However, this approach fails to capture extreme tail bias (Jones, 2021).", "Limitations", "limitation_counterevidence"),
    ]
    for sentence, section, expected_cat in cases:
        cat, aspect = classify_citation_role(sentence, section)
        assert cat in CITATION_CATEGORIES
        assert cat == expected_cat
        assert aspect


def test_verify_quote_anti_hallucination_and_write_local(tmp_path):
    proj = tmp_path / "proj"
    (proj / "raw" / "floods").mkdir(parents=True)
    (proj / "raw" / "floods" / "smith2023-urban-flood-models.md").write_text(
        "---\n"
        'title: "Urban flood models"\n'
        "year: 2023\n"
        'doi: "10.1016/j.jhydrol.2023.01"\n'
        "status: unread\n"
        "---\n\n"
        "## Summary\n\n"
        "The calibrated hydrodynamic model reduced urban flood depth error by 24% across coastal gauges.\n",
        encoding="utf-8",
    )
    ms = proj / "paper.md"
    ms.write_text(
        "# Results\n\n"
        "The model reduces depth error (Smith, 2023). "
        "Another claim cites (Smith, 2023).\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Urban flood models. Journal of Hydrology. 10.1016/j.jhydrol.2023.01\n",
        encoding="utf-8",
    )

    zot = FakeZotero(
        items=[
            {
                "key": "ZITEM1",
                "data": {
                    "key": "ZITEM1",
                    "itemType": "journalArticle",
                    "title": "Urban flood models",
                    "date": "2023",
                    "DOI": "10.1016/j.jhydrol.2023.01",
                    "tags": [],
                    "collections": [],
                },
            }
        ],
        children={
            "ZITEM1": [
                {"key": "PDF1", "data": {"key": "PDF1", "itemType": "attachment", "contentType": "application/pdf"}}
            ]
        },
    )

    enrichment = {
        "assessments": [
            {
                "occurrence_id": "occ-1",
                "verdict": "supported",
                "category": "empirical_comparison",
                "cited_aspect": "24% flood depth error reduction",
                "evidence_quote": "reduced urban flood depth error by 24% across coastal gauges",
                "pdf_page": 5,
            },
            {
                "occurrence_id": "occ-2",
                "verdict": "supported",
                "evidence_quote": "This completely fabricated quote does not exist anywhere in the paper",
                "pdf_page": 9,
            },
        ]
    }

    res = verify_manuscript_citations(
        proj,
        manuscript=ms,
        zotero_client=zot,
        enrichment=enrichment,
        write_local=True,
    )
    assert res["ok"] is True
    assert res["summary"]["zotero_matched"] == 1
    assert res["summary"]["obsidian_matched"] == 1
    assert res["summary"]["quote_warnings"] == 1

    occ1, occ2 = res["occurrences"]
    assert occ1["verdict"] == "supported"
    assert occ1["quote_verified"] is True
    assert occ1["cited_aspect"] == "24% flood depth error reduction"
    assert occ1["zotero_pdf_key"] == "PDF1"

    # Fabricated quote downgraded supported -> nuance_needed
    assert occ2["quote_verified"] is False
    assert occ2["verdict"] == "nuance_needed"

    # Local .paper artifacts written
    assert (proj / ".paper" / "citation_audit.yml").is_file()
    assert (proj / ".paper" / "citation_audit.md").is_file()
    assert (proj / ".paper" / "manuscript_citations.bib").is_file()
    audit_yml = yaml.safe_load((proj / ".paper" / "citation_audit.yml").read_text(encoding="utf-8"))
    assert audit_yml["manuscript_slug"] == "paper"
    schema_path = Path(__file__).resolve().parent.parent / "skills" / "paper-memory-builder" / "references" / "citation_audit.schema.json"
    if schema_path.is_file():
        from jsonschema import Draft202012Validator

        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator(schema).validate(audit_yml)


# ---------------------------------------------------------------------------
# 4. Clean Idempotent 4-Mode Sync & Fail-Closed Gate
# ---------------------------------------------------------------------------

def test_sync_dry_run_authenticity_gate_and_idempotent_obsidian_zotero(tmp_path):
    proj = tmp_path / "vault"
    (proj / "raw" / "hydro").mkdir(parents=True)
    existing_note = proj / "raw" / "hydro" / "smith2023-urban-flood-models.md"
    existing_note.write_text(
        "---\n"
        'title: "Urban flood models"\n'
        "year: 2023\n"
        'doi: "10.1016/j.jhydrol.2023.01"\n'
        "zotero-key: ZITEM1\n"
        "status: unread\n"
        "---\n\n"
        "User personal notes that must never be deleted.\n\n"
        "<!-- research-hub:citation-usage:other-paper:start -->\n"
        "Other manuscript block\n"
        "<!-- research-hub:citation-usage:other-paper:end -->\n",
        encoding="utf-8",
    )
    stale_note = proj / "raw" / "hydro" / "stale2020-old-paper.md"
    stale_note.write_text(
        "---\ntitle: \"Old paper\"\nyear: 2020\ndoi: \"10.1000/old\"\nstatus: cited\n---\n\n"
        "Keep user text.\n\n"
        "<!-- research-hub:citation-usage:my-study:start -->\n"
        "Stale usage block\n"
        "<!-- research-hub:citation-usage:my-study:end -->\n",
        encoding="utf-8",
    )

    ms = proj / "my_study.md"
    ms.write_text(
        "# Introduction\n\n"
        "Flood models matter (Smith, 2023). New verified work (Lee, 2024). Unverified work (Fake, 2024).\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Urban flood models. Journal of Hydrology. 10.1016/j.jhydrol.2023.01\n"
        "[2] Lee, K. (2024). Verified new paper. Water Journal. 10.1000/verified-lee-2024\n"
        "[3] Fake, N. (2024). Missing identifier paper without DOI or arXiv.\n",
        encoding="utf-8",
    )

    zot = FakeZotero(
        items=[
            {
                "key": "ZITEM1",
                "data": {
                    "key": "ZITEM1",
                    "itemType": "journalArticle",
                    "title": "Urban flood models",
                    "date": "2023",
                    "DOI": "10.1016/j.jhydrol.2023.01",
                    "tags": [],
                    "collections": [],
                },
            }
        ],
        children={
            "ZITEM1": [
                {"key": "PDF1", "data": {"key": "PDF1", "itemType": "attachment", "contentType": "application/pdf"}},
                {"key": "USERNOTE", "data": {"key": "USERNOTE", "itemType": "note", "note": "<p>User note</p>", "tags": []}},
            ]
        },
        collections=[
            {"key": "COL_MS", "data": {"key": "COL_MS", "name": "manuscripts", "parentCollection": False}},
        ],
    )

    enrichment = {
        "assessments": [
            {
                "cite_key": "",
                "doi": "10.1016/j.jhydrol.2023.01",
                "verdict": "supported",
                "category": "methodology_model",
                "cited_aspect": "Calibrated urban flood depth model",
                "evidence_quote": "User personal notes",  # skip check if not in note; let's test clean flow
                "pdf_page": 3,
            }
        ],
        "candidate_additions": [
            {
                "candidate_id": "cand-good",
                "target_section": "Discussion",
                "target_claim": "Compare adaptive policies",
                "category": "empirical_comparison",
                "cited_aspect": "Policy comparison benchmark",
                "rationale": "Strong empirical baseline",
                "title": "Adaptive flood policy benchmark",
                "authors": ["Wang, L."],
                "year": 2024,
                "doi": "10.1000/cand-good-2024",
                "approved": False,
            },
            {
                "candidate_id": "cand-bad",
                "target_section": "Discussion",
                "category": "background_framing",
                "title": "No DOI candidate",
                "authors": ["Ghost, X."],
                "year": 2024,
                "approved": True,
            },
        ],
    }
    # Clear evidence_quote on occ matching ZITEM1 so it isn't downgraded by personal note text
    enrichment["assessments"][0]["evidence_quote"] = ""

    def _verify_id(doi="", arxiv_id="", **_kw):
        return doi in {"10.1000/verified-lee-2024", "10.1000/cand-good-2024"}

    # Dry run first
    dry = sync_manuscript_citations(
        proj,
        manuscript=ms,
        manuscript_slug="my-study",
        zotero_client=zot,
        enrichment=enrichment,
        approve_candidates="cand-good,cand-bad",
        verify_identifier_fn=_verify_id,
    )
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["zotero_backup_reminder"] == ZOTERO_BACKUP_REMINDER
    assert not (proj / "manuscripts" / "my-study" / "00_citation_map.md").exists()
    assert len(zot.created_items) == 0
    assert len(zot.created_notes) == 0

    # Quarantined: Fake 2024 (no DOI/arXiv) + cand-bad (no DOI/arXiv)
    q_ids = {q["ref_id"] for q in dry["quarantined_items"]}
    assert "ref-3" in q_ids
    assert "cand-bad" in q_ids

    # Apply sync
    applied = sync_manuscript_citations(
        proj,
        manuscript=ms,
        manuscript_slug="my-study",
        zotero_client=zot,
        enrichment=enrichment,
        approve_candidates="cand-good,cand-bad",
        verify_identifier_fn=_verify_id,
        apply=True,
    )
    assert applied["ok"] is True
    assert applied["dry_run"] is False

    # Obsidian outputs
    cmap = proj / "manuscripts" / "my-study" / "00_citation_map.md"
    cbase = proj / "manuscripts" / "my-study" / "citations.base"
    assert cmap.is_file()
    assert cbase.is_file()
    cmap_text = cmap.read_text(encoding="utf-8")
    assert "[[smith2023-urban-flood-models|Urban flood models]]" in cmap_text
    assert "zotero://select/library/items/ZITEM1" in cmap_text
    assert "zotero://open-pdf/library/items/PDF1?page=3" in cmap_text

    base_data = yaml.safe_load(cbase.read_text(encoding="utf-8"))
    assert len(base_data["views"]) == 3

    # Existing note reused in place, status -> cited, other-paper block preserved
    updated_existing = existing_note.read_text(encoding="utf-8")
    assert "status: cited" in updated_existing
    assert "User personal notes that must never be deleted." in updated_existing
    assert "Other manuscript block" in updated_existing
    assert "<!-- research-hub:citation-usage:my-study:start -->" in updated_existing
    # No duplicate note created for Smith 2023
    assert len(list((proj / "raw").rglob("*smith2023*.md"))) == 1

    # Stale block stripped on uncited paper
    assert "Stale usage block" not in stale_note.read_text(encoding="utf-8")
    assert "Keep user text." in stale_note.read_text(encoding="utf-8")

    # Verified new notes created (Lee 2024 + cand-good), Fake & cand-bad NOT created
    all_raw_texts = "\n".join(p.read_text(encoding="utf-8") for p in (proj / "raw").rglob("*.md"))
    assert "10.1000/verified-lee-2024" in all_raw_texts
    assert "10.1000/cand-good-2024" in all_raw_texts
    assert "Missing identifier paper" not in all_raw_texts
    assert "No DOI candidate" not in all_raw_texts

    # Zotero: case-insensitive Manuscripts parent reused, 1 sub-collection created
    assert sum(1 for c in zot.collections_db if c["data"]["name"].lower() == "manuscripts") == 1
    assert sum(1 for c in zot.collections_db if c["data"]["name"] == "my-study") == 1
    # ZITEM1 has 1 owned note + original USERNOTE untouched
    z1_notes = [c for c in zot.children_db["ZITEM1"] if c["data"]["itemType"] == "note"]
    assert len(z1_notes) == 2
    owned_z1 = [c for c in z1_notes if any(t["tag"] == "research-hub:citation-audit:my-study:v1" for t in c["data"]["tags"])]
    assert len(owned_z1) == 1
    assert "zotero://open-pdf/library/items/PDF1?page=3" in owned_z1[0]["data"]["note"]

    # Re-run sync -> idempotent noop (0 new collections, 0 new items, 0 new/updated notes)
    prev_created_items = len(zot.created_items)
    prev_created_notes = len(zot.created_notes)
    prev_updated_items = len(zot.updated_items)
    rerun = sync_manuscript_citations(
        proj,
        manuscript=ms,
        manuscript_slug="my-study",
        zotero_client=zot,
        enrichment=enrichment,
        approve_candidates="cand-good,cand-bad",
        verify_identifier_fn=_verify_id,
        apply=True,
    )
    assert rerun["ok"] is True
    assert len(zot.created_items) == prev_created_items
    assert len(zot.created_notes) == prev_created_notes
    assert len(zot.updated_items) == prev_updated_items
    assert any(a["action"] == "noop_note" for a in rerun["zotero_actions"])
    assert any(a["action"] == "noop_note" for a in rerun["obsidian_actions"])

    # Clean mode removes only managed blocks, manuscript dir, owned Zotero notes, and rh:ms:<slug> tag
    cleaned = sync_manuscript_citations(
        proj,
        manuscript_slug="my-study",
        zotero_client=zot,
        clean=True,
        apply=True,
    )
    assert cleaned["ok"] is True
    assert not (proj / "manuscripts" / "my-study").exists()
    cleaned_existing = existing_note.read_text(encoding="utf-8")
    assert "<!-- research-hub:citation-usage:my-study:start -->" not in cleaned_existing
    assert "Other manuscript block" in cleaned_existing
    assert "User personal notes that must never be deleted." in cleaned_existing
    remaining_z1_notes = [c for c in zot.children_db["ZITEM1"] if c["data"]["itemType"] == "note"]
    assert len(remaining_z1_notes) == 1
    assert remaining_z1_notes[0]["key"] == "USERNOTE"
    z1_tags = {t["tag"] for t in zot.item("ZITEM1")["data"]["tags"]}
    assert "rh:ms:my-study" not in z1_tags


def test_sync_attach_pdfs_and_offline_trust(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    ms = proj / "paper.md"
    ms.write_text(
        "# Intro\n\nSee (Doe, 2024).\n\n# References\n\n"
        "[1] Doe, A. (2024). Offline trusted paper. Test Journal. 10.1000/offline-2024\n",
        encoding="utf-8",
    )
    zot = FakeZotero()
    attach_calls: list[list] = []
    monkeypatch.setattr(
        "research_hub.zotero.pdf_attach.attach_pdfs",
        lambda client, plans, **kw: attach_calls.append(list(plans)) or {},
    )

    res = sync_manuscript_citations(
        proj,
        manuscript=ms,
        zotero_client=zot,
        obsidian_mode="off",
        offline_trust_identifiers=True,
        attach_pdfs=True,
        apply=True,
    )
    assert res["ok"] is True
    assert len(zot.created_items) == 1
    assert len(attach_calls) == 1
    assert attach_calls[0][0].doi == "10.1000/offline-2024"


# ---------------------------------------------------------------------------
# 5. CLI, Entrypoints, and MCP Tool Surface
# ---------------------------------------------------------------------------

def test_cli_entrypoints_and_mcp_tools(tmp_path, capsys, monkeypatch):
    proj = tmp_path / "cli_proj"
    proj.mkdir()
    ms = proj / "draft.md"
    ms.write_text(
        "# Intro\n\nWater cycle (Smith, 2023).\n\n# References\n\n"
        "[1] Smith, J. (2023). Water cycle. Hydrology. 10.1000/wc-2023\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("RESEARCH_HUB_NO_ZOTERO", "1")

    # Parser registration
    parser = build_parser()
    parsed = parser.parse_args(["context", "verify-citations", "--project", str(proj), "--manuscript", str(ms), "--json"])
    assert parsed.context_command == "verify-citations"

    # CLI dispatch via cli_main
    rc_v = cli_main(["context", "verify-citations", "--project", str(proj), "--manuscript", str(ms), "--json"])
    assert rc_v == 0
    out_v = json.loads(capsys.readouterr().out)
    assert out_v["ok"] is True
    assert out_v["summary"]["total_occurrences"] == 1

    # Standalone entrypoints
    rc_ep1 = cli_verify_citations(["--project", str(proj), "--manuscript", str(ms), "--write-local", "--json"])
    assert rc_ep1 == 0
    out_ep1 = json.loads(capsys.readouterr().out)
    assert len(out_ep1["written_files"]) == 3

    rc_ep2 = cli_sync_citations(["--project", str(proj), "--manuscript", str(ms), "--dry-run", "--json"])
    assert rc_ep2 == 0
    out_ep2 = json.loads(capsys.readouterr().out)
    assert out_ep2["dry_run"] is True

    # MCP tools
    t_verify = _get_mcp_tool(mcp_server.mcp, "verify_manuscript_citations")
    t_sync = _get_mcp_tool(mcp_server.mcp, "sync_manuscript_citations")
    assert t_verify is not None
    assert t_sync is not None

    fn_verify = getattr(t_verify, "fn", t_verify)
    fn_sync = getattr(t_sync, "fn", t_sync)
    mcp_v = fn_verify(project_root=str(proj), manuscript=str(ms))
    assert mcp_v["ok"] is True
    mcp_s = fn_sync(project_root=str(proj), manuscript=str(ms))
    assert mcp_s["ok"] is True
    assert mcp_s["dry_run"] is True

    # MCP annotations for verify_manuscript_citations accurately reflect write_local=True
    assert t_verify.annotations.readOnlyHint is False
    assert t_verify.annotations.destructiveHint is False
    assert t_verify.annotations.idempotentHint is True
    assert t_verify.annotations.openWorldHint is True


# ---------------------------------------------------------------------------
# 6. Round 1 Regression Tests (Security, Enrichment, Regex, Tag Pruning, Pagination)
# ---------------------------------------------------------------------------

def test_docx_rejects_doctype_entity_and_oversized_member(tmp_path, monkeypatch):
    from research_hub import citation_verifier as cv

    # 1. <!DOCTYPE / <!ENTITY rejected before ET.fromstring
    called = {"fromstring": 0}
    real_fromstring = cv.ET.fromstring

    def _spy_fromstring(*args, **kwargs):
        called["fromstring"] += 1
        return real_fromstring(*args, **kwargs)

    monkeypatch.setattr(cv.ET, "fromstring", _spy_fromstring)

    for tag, xml_doc in (
        (
            "doctype",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ELEMENT foo ANY>]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>',
        ),
        (
            "entity",
            '<?xml version="1.0"?><!ENTITY xxe SYSTEM "file:///etc/passwd"><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>',
        ),
    ):
        p = tmp_path / f"bad_{tag}.docx"
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("word/document.xml", xml_doc)
        with pytest.raises(ValueError, match="DOCTYPE/ENTITY"):
            cv._read_docx_blocks(p)
        ext = extract_manuscript_citations(p)
        assert ext["ok"] is False
        assert "DOCTYPE/ENTITY" in ext["error"]
    assert called["fromstring"] == 0

    # 2. Oversized word/document.xml rejected cleanly
    big_docx = tmp_path / "oversized.docx"
    _make_docx(big_docx, '<w:p><w:r><w:t>' + ("A" * 4096) + '</w:t></w:r></w:p>')
    monkeypatch.setattr(cv, "_DOCX_MAX_XML_BYTES", 1024)
    with pytest.raises(ValueError, match="size limit"):
        cv._read_docx_blocks(big_docx)
    ext_big = extract_manuscript_citations(big_docx)
    assert ext_big["ok"] is False
    assert "size limit" in ext_big["error"]

    # 3. Oversized zip archive rejected cleanly
    monkeypatch.setattr(cv, "_DOCX_MAX_XML_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(cv, "_DOCX_MAX_ZIP_BYTES", 64)
    with pytest.raises(ValueError, match="archive exceeds size limit"):
        cv._read_docx_blocks(big_docx)


def test_enrichment_matches_ref_key_and_manuscript_section_multi_section(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    ms = proj / "paper.md"
    ms.write_text(
        "# 1. Introduction\n\n"
        "Background framing cites [@smith2023] and [@lee2024].\n\n"
        "# 2. Methods\n\n"
        "Bootstrap procedure follows [@smith2023] and [@lee2024].\n",
        encoding="utf-8",
    )
    (proj / "refs.bib").write_text(
        "@article{smith2023, title={Stratified Bootstrap}, author={Smith, J.}, year={2023}, doi={10.1000/smith23}}\n"
        "@article{lee2024, title={Baseline Study}, author={Lee, K.}, year={2024}, doi={10.1000/lee24}}\n",
        encoding="utf-8",
    )

    enrichment = {
        "assessments": [
            {
                "ref_key": "smith2023",
                "manuscript_section": "1. Introduction",
                "category": "background_framing",
                "cited_aspect": "Intro prevalence claim",
                "verdict": "supported",
            },
            {
                "ref_key": "smith2023",
                "manuscript_section": "2. Methods",
                "category": "methodology_model",
                "cited_aspect": "Two-stage stratified bootstrap estimator (Eq. 4)",
                "verdict": "nuance_needed",
            },
            {
                "ref_key": "lee2024",
                "cited_aspect": "Section-agnostic fallback via ref_key",
                "verdict": "supported",
            },
        ]
    }
    res = verify_manuscript_citations(proj, manuscript=ms, zotero_mode="off", obsidian_mode="off", enrichment=enrichment)
    assert res["ok"] is True
    occs = res["occurrences"]
    assert len(occs) == 4

    smith_intro = next(o for o in occs if o["cite_key"] == "smith2023" and o["manuscript_section"] == "1. Introduction")
    smith_methods = next(o for o in occs if o["cite_key"] == "smith2023" and o["manuscript_section"] == "2. Methods")
    assert smith_intro["verdict"] == "supported"
    assert smith_intro["cited_aspect"] == "Intro prevalence claim"
    assert smith_methods["verdict"] == "nuance_needed"
    assert smith_methods["category"] == "methodology_model"
    assert smith_methods["cited_aspect"] == "Two-stage stratified bootstrap estimator (Eq. 4)"

    lee_occs = [o for o in occs if o["cite_key"] == "lee2024"]
    assert all(o["verdict"] == "supported" and o["cited_aspect"] == "Section-agnostic fallback via ref_key" for o in lee_occs)


def test_unicode_narrative_initials_and_nested_latex_section_headings(tmp_path):
    md = tmp_path / "unicode.md"
    md.write_text(
        "# Results\n\n"
        "Öztürk (2023) and Šimůnek & van Genuchten (2022) demonstrated high accuracy.\n\n"
        "# References\n\n"
        "[1] Öztürk, A. (2023). Coastal hydrology. Water. 10.1000/ozturk-2023\n"
        "[2] Šimůnek, J., & van Genuchten, M. (2022). Vadose transport. Hydrol. 10.1000/simunek-2022\n",
        encoding="utf-8",
    )
    ext_md = extract_manuscript_citations(md)
    assert ext_md["ok"] is True
    assert ext_md["cited_not_in_references"] == []
    assert ext_md["uncited_references"] == []
    assert len(ext_md["occurrences"]) == 2

    tex = tmp_path / "nested.tex"
    tex.write_text(
        "\\section{Study of \\textit{Urban} {Floods}}\\label{sec:intro}\n"
        "Prior evidence \\citep{alpha2023} is clear.\n"
        "\\subsection{\\textbf{References}}\n"
        "\\bibitem{alpha2023} Alpha, A. (2023). Nested heading test. Test J. 10.1000/alpha-23\n",
        encoding="utf-8",
    )
    ext_tex = extract_manuscript_citations(tex)
    assert ext_tex["ok"] is True
    assert len(ext_tex["occurrences"]) == 1
    assert ext_tex["occurrences"][0]["manuscript_section"] == "Study of \\textit{Urban} {Floods}"
    assert ext_tex["cited_not_in_references"] == []
    assert ext_tex["uncited_references"] == []


def test_zotero_tag_pruning_dry_run_collection_visibility_and_clean_pagination(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    ms = proj / "paper.md"
    ms.write_text(
        "# Methods\n\n"
        "Model uses (Smith, 2023) and (Shared, 2022).\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Primary paper. J. Hydrol. 10.1000/smith-prune\n"
        "[2] Shared, B. (2022). Multi-manuscript paper. Water. 10.1000/shared-2022\n",
        encoding="utf-8",
    )
    zot = FakeZotero(
        items=[
            {
                "key": "Z_PRUNE",
                "data": {
                    "key": "Z_PRUNE",
                    "itemType": "journalArticle",
                    "title": "Primary paper",
                    "date": "2023",
                    "DOI": "10.1000/smith-prune",
                    "tags": [
                        {"tag": "user:keep"},
                        {"tag": "rh:ms:my-study"},
                        {"tag": "rh:cite:nuance_needed"},
                        {"tag": "rh:role:background_framing"},
                    ],
                    "collections": [],
                },
            },
            {
                "key": "Z_SHARED",
                "data": {
                    "key": "Z_SHARED",
                    "itemType": "journalArticle",
                    "title": "Multi-manuscript paper",
                    "date": "2022",
                    "DOI": "10.1000/shared-2022",
                    "tags": [
                        {"tag": "rh:ms:other-paper"},
                        {"tag": "rh:cite:contradicted"},
                        {"tag": "rh:role:limitation_counterevidence"},
                    ],
                    "collections": [],
                },
            },
        ]
    )
    enrichment = {
        "assessments": [
            {"doi": "10.1000/smith-prune", "verdict": "supported", "category": "methodology_model"},
            {"doi": "10.1000/shared-2022", "verdict": "supported", "category": "methodology_model"},
        ]
    }

    # Dry run: Manuscripts/my-study does not exist yet -> planned add_to_collection + remove_tags visible
    dry = sync_manuscript_citations(
        proj,
        manuscript=ms,
        manuscript_slug="my-study",
        zotero_client=zot,
        obsidian_mode="off",
        enrichment=enrichment,
        dry_run=True,
    )
    assert dry["ok"] is True
    assert any(
        a["action"] == "add_to_collection"
        and a["item_key"] == "Z_PRUNE"
        and a["collection_key"] == "planned:Manuscripts/my-study"
        for a in dry["zotero_actions"]
    )
    assert any(
        a["action"] == "remove_tags"
        and a["item_key"] == "Z_PRUNE"
        and set(a["tags"]) == {"rh:cite:nuance_needed", "rh:role:background_framing"}
        for a in dry["zotero_actions"]
    )
    # Shared item belonging to other-paper must NOT prune rh:cite/rh:role tags
    assert not any(a["action"] == "remove_tags" and a["item_key"] == "Z_SHARED" for a in dry["zotero_actions"])

    # Apply: stale tags replaced cleanly, user:keep preserved
    applied = sync_manuscript_citations(
        proj,
        manuscript=ms,
        manuscript_slug="my-study",
        zotero_client=zot,
        obsidian_mode="off",
        enrichment=enrichment,
        apply=True,
    )
    assert applied["ok"] is True
    z_prune_tags = {t["tag"] for t in zot.item("Z_PRUNE")["data"]["tags"]}
    assert z_prune_tags == {"user:keep", "rh:ms:my-study", "rh:cite:supported", "rh:role:methodology_model"}
    z_shared_tags = {t["tag"] for t in zot.item("Z_SHARED")["data"]["tags"]}
    assert {"rh:ms:other-paper", "rh:cite:contradicted", "rh:ms:my-study", "rh:cite:supported"} <= z_shared_tags

    # Clean pagination: >100 tagged items (120 items) all cleaned via paginated _read / search_by_tag
    from tests.test_citation_verifier_e2e import FakeZoteroDualClient

    many_items = [
        {
            "key": f"BULK{i:03d}",
            "data": {
                "key": f"BULK{i:03d}",
                "itemType": "journalArticle",
                "title": f"Paper {i}",
                "tags": [{"tag": "rh:ms:bulk-ms"}],
                "collections": [],
            },
        }
        for i in range(120)
    ]
    bulk_zot = FakeZoteroDualClient(items=many_items)
    cleaned = sync_manuscript_citations(
        proj,
        manuscript_slug="bulk-ms",
        zotero_client=bulk_zot,
        obsidian_mode="off",
        clean=True,
        apply=True,
    )
    assert cleaned["ok"] is True
    assert len(cleaned["zotero_actions"]) == 120
    assert all(
        "rh:ms:bulk-ms" not in {t["tag"] for t in it["data"]["tags"]}
        for it in bulk_zot.items_db
    )
