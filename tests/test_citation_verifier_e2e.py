"""End-to-end tests for manuscript citation verification and 4-mode Zotero/Obsidian sync."""

from __future__ import annotations

import json
import os
from pathlib import Path
import site
import subprocess
import sys
import zipfile

from jsonschema import Draft202012Validator
import pytest
import yaml

from research_hub import mcp_server
from research_hub.citation_verifier import (
    CITATION_CATEGORIES,
    ZOTERO_BACKUP_REMINDER,
    extract_manuscript_citations,
    sync_manuscript_citations,
    verify_manuscript_citations,
)
from tests._mcp_helpers import _get_mcp_tool


REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
SCHEMA_PATH = (
    REPO_ROOT
    / "skills"
    / "paper-memory-builder"
    / "references"
    / "citation_audit.schema.json"
)


class FakeZoteroDualClient:
    """In-memory sandbox mimicking ZoteroDualClient (`_read`, `web`, and dual helpers)."""

    def __init__(
        self,
        *,
        items: list[dict] | None = None,
        children: dict[str, list[dict]] | None = None,
        collections: list[dict] | None = None,
        api_key: str = "sandbox-key",
        user_id: str = "777777",
    ) -> None:
        self.api_key = api_key
        self.user_id = user_id
        self.items_db: list[dict] = list(items or [])
        self.children_db: dict[str, list[dict]] = {k: list(v) for k, v in (children or {}).items()}
        self.collections_db: list[dict] = list(collections or [])
        self.created_items: list[dict] = []
        self.created_notes: list[dict] = []
        self.created_collections: list[dict] = []
        self.updated_items: list[dict] = []
        self.deleted_keys: list[str] = []
        self._seq = 100
        self.web = self

    def _next_key(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}{self._seq}"

    def _read(self, method_name: str, *args, **kwargs):
        if method_name == "items":
            tag = kwargs.get("tag")
            q = kwargs.get("q")
            start = int(kwargs.get("start", 0) or 0)
            limit = int(kwargs.get("limit", 100) or 100)
            pool = list(self.items_db)
            if tag:
                pool = [
                    it for it in pool
                    if any(t.get("tag") == tag for t in (it.get("data", {}).get("tags") or []))
                ]
            if q:
                ql = str(q).lower()
                pool = [
                    it for it in pool
                    if ql in str(it.get("data", {}).get("title") or "").lower()
                    or ql in str(it.get("data", {}).get("DOI") or "").lower()
                ]
            return pool[start : start + limit]
        if method_name == "item":
            return self.item(args[0])
        if method_name == "collections":
            return list(self.collections_db)
        if method_name == "children":
            return list(self.children_db.get(args[0], []))
        raise ValueError(f"Unsupported _read method: {method_name}")

    def item(self, key: str) -> dict:
        for it in self.items_db:
            if it.get("key") == key:
                return it
        for ch_list in self.children_db.values():
            for ch in ch_list:
                if ch.get("key") == key:
                    return ch
        raise KeyError(key)

    def get_collections(self) -> list[dict]:
        return list(self.collections_db)

    def create_collection(self, name: str, parent_key=False) -> dict:
        key = self._next_key("COL")
        rec = {
            "key": key,
            "data": {"key": key, "name": name, "parentCollection": parent_key},
        }
        self.collections_db.append(rec)
        self.created_collections.append(rec)
        return {"successful": {"0": {"key": key}}}

    def get_children(self, key: str) -> list[dict]:
        return list(self.children_db.get(key, []))

    def search(self, query: str, limit: int = 25) -> list[dict]:
        return self._read("items", q=query, limit=limit)

    def search_by_tag(self, tag: str, limit: int = 50) -> list[dict]:
        return self._read("items", tag=tag, limit=limit)

    def get_template(self, item_type: str = "journalArticle") -> dict:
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

    def create_item(self, item_data: dict) -> dict:
        key = self._next_key("ZIT")
        rec = {"key": key, "data": {**item_data, "key": key}}
        self.items_db.append(rec)
        self.created_items.append(rec)
        return {"successful": {"0": {"key": key}}}

    def create_note(self, parent_key: str, title: str, content: str, tags=None) -> dict:
        key = self._next_key("ZNT")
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

    def update_item(self, key_or_data, updates: dict | None = None) -> dict:
        if updates is None and isinstance(key_or_data, dict):
            key = key_or_data["key"]
            target = self.item(key)
            target["data"] = dict(key_or_data)
            self.updated_items.append(dict(target["data"]))
            return {"ok": True}
        key = str(key_or_data)
        target = self.item(key)
        for fld, val in (updates or {}).items():
            target["data"][fld] = val
        self.updated_items.append(dict(target["data"]))
        return {"ok": True}

    def add_tags(self, key: str, new_tags: list[str]) -> None:
        it = self.item(key)
        existing = [t.get("tag") for t in it["data"].get("tags", [])]
        for t in new_tags:
            if t not in existing:
                it["data"].setdefault("tags", []).append({"tag": t})
        self.updated_items.append(dict(it["data"]))

    def remove_tags(self, key: str, tags_to_remove: list[str]) -> None:
        it = self.item(key)
        rm = set(tags_to_remove)
        it["data"]["tags"] = [t for t in it["data"].get("tags", []) if t.get("tag") not in rm]
        self.updated_items.append(dict(it["data"]))

    def move_to_collection(self, item_key: str, collection_key: str) -> None:
        it = self.item(item_key)
        colls = it["data"].setdefault("collections", [])
        if collection_key not in colls:
            colls.append(collection_key)
        self.updated_items.append(dict(it["data"]))

    def delete_item(self, key: str) -> dict:
        self.deleted_keys.append(key)
        for pkey, ch_list in self.children_db.items():
            self.children_db[pkey] = [c for c in ch_list if c.get("key") != key]
        return {"ok": True, "key": key, "error": None}


def _make_docx(path: Path, body_xml: str) -> None:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-officedocument.relationships+xml"/>'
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
        f"<w:body>{body_xml}</w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)


def _isolated_env(tmp_home: Path, *, no_zotero: bool = True) -> dict[str, str]:
    tmp_home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    py_paths = [str(SRC_DIR)]
    user_site = site.getusersitepackages()
    if user_site:
        py_paths.append(user_site)
    if env.get("PYTHONPATH"):
        py_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    env["HOME"] = str(tmp_home)
    env["USERPROFILE"] = str(tmp_home)
    env["APPDATA"] = str(tmp_home / "AppData" / "Roaming")
    env["LOCALAPPDATA"] = str(tmp_home / "AppData" / "Local")
    env["RESEARCH_HUB_CONFIG"] = str(tmp_home / "no_such_config.json")
    env.pop("RESEARCH_HUB_ROOT", None)
    env.pop("ZOTERO_API_KEY", None)
    env.pop("ZOTERO_LIBRARY_ID", None)
    if no_zotero:
        env["RESEARCH_HUB_NO_ZOTERO"] = "1"
    else:
        env.pop("RESEARCH_HUB_NO_ZOTERO", None)
    return env


def _run_cli(args: list[str], *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "research_hub", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


# ---------------------------------------------------------------------------
# E2E: Formats (.md, .tex+.bib, .docx with <w:del>)
# ---------------------------------------------------------------------------

def test_e2e_extraction_across_md_tex_bib_and_docx_tracked_deletions(tmp_path):
    # 1. Markdown with Pandoc, author-year, numeric ranges, and CJK heading
    md_dir = tmp_path / "md_case"
    md_dir.mkdir()
    md_path = md_dir / "paper.md"
    md_path.write_text(
        "# Introduction\n\n"
        "Climate extremes challenge urban drainage (Smith, 2023; Chen & Lin, 2024, p. 4). "
        "Foundational datasets [@doe2022] and benchmarks [1, 3-4] confirm exposure. "
        "Missing ref (Phantom, 2025).\n\n"
        "# 參考文獻\n\n"
        "[1] Smith, J. (2023). Urban drainage resilience. Hydrology Journal. https://doi.org/10.1000/smith-2023\n"
        "[2] Chen, W., & Lin, Y. (2024). Coupled risk. WRR. arXiv:2402.00001\n"
        "[3] Doe, A. (2022). Benchmark flood datasets. ESSD. 10.1000/doe-2022\n"
        "[4] Park, H. (2021). Sensitivity benchmark. Water Letters. 10.1000/park-2021\n"
        "[5] Unused, Q. (2019). Never cited in body. Archive. 10.1000/unused-2019\n",
        encoding="utf-8",
    )
    (md_dir / "md_refs.bib").write_text(
        "@article{doe2022, title={Benchmark flood datasets}, author={Doe, Alice}, year={2022}, journal={ESSD}, doi={10.1000/doe-2022}}\n",
        encoding="utf-8",
    )
    ext_md = extract_manuscript_citations(md_path)
    assert ext_md["ok"] is True
    assert ext_md["format"] == "md"
    assert len(ext_md["cited_not_in_references"]) == 1
    assert "Phantom, 2025" in ext_md["cited_not_in_references"][0]["raw_citation"]
    assert {u["ref_number"] for u in ext_md["uncited_references"]} == {5}

    # 2. LaTeX + companion .bib (with % comments stripped)
    tex_dir = tmp_path / "tex_case"
    tex_dir.mkdir()
    tex_path = tex_dir / "manuscript.tex"
    tex_path.write_text(
        "\\section{Introduction}\n"
        "% \\cite{ignored_comment}\n"
        "Prior simulations \\citep{alpha2023} and \\citet{beta2024} motivate our work.\n"
        "\\subsection{Methods}\n"
        "We calibrate following \\parencite{alpha2023}.\n"
        "\\bibliography{library}\n",
        encoding="utf-8",
    )
    (tex_dir / "library.bib").write_text(
        "@article{alpha2023, title={Alpha Hydrology}, author={Alpha, A.}, year={2023}, doi={10.1000/alpha}}\n"
        "@article{beta2024, title={Beta Surrogates}, author={Beta, B.}, year={2024}, doi={10.1000/beta}}\n"
        "@article{ignored_comment, title={Commented Out}, author={Ghost, G.}, year={2020}, doi={10.1000/ghost}}\n",
        encoding="utf-8",
    )
    ext_tex = extract_manuscript_citations(tex_path)
    assert ext_tex["ok"] is True
    assert ext_tex["format"] == "tex"
    assert [o["cite_key"] for o in ext_tex["occurrences"]] == ["alpha2023", "beta2024", "alpha2023"]
    assert ext_tex["cited_not_in_references"] == []
    assert [u["cite_key"] for u in ext_tex["uncited_references"]] == ["ignored_comment"]

    # 3. DOCX with <w:del> tracked deletions and CJK References heading
    docx_dir = tmp_path / "docx_case"
    docx_dir.mkdir()
    docx_path = docx_dir / "draft.docx"
    body_xml = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Results</w:t></w:r></w:p>'
        '<w:p>'
        '<w:r><w:t>Empirical accuracy exceeds </w:t></w:r>'
        '<w:del w:id="1" w:author="Reviewer"><w:r><w:delText>(DeletedOld, 2017)</w:delText></w:r></w:del>'
        '<w:r><w:t>(KeptStudy, 2023) on coastal gauges.</w:t></w:r>'
        '</w:p>'
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>參考文獻</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>KeptStudy, K. (2023). Coastal gauge evaluation. J. Hydrol. 10.1000/kept-2023</w:t></w:r></w:p>'
    )
    _make_docx(docx_path, body_xml)
    ext_docx = extract_manuscript_citations(docx_path)
    assert ext_docx["ok"] is True
    assert ext_docx["format"] == "docx"
    cites = [o["raw_citation"] for o in ext_docx["occurrences"]]
    assert cites == ["(KeptStudy, 2023)"]
    assert ext_docx["cited_not_in_references"] == []
    assert ext_docx["uncited_references"] == []


# ---------------------------------------------------------------------------
# Mode 1: Standalone .paper/ (No Zotero, No Obsidian) via CLI & MCP
# ---------------------------------------------------------------------------

def test_e2e_mode1_standalone_cli_and_mcp_zero_leakage(tmp_path, monkeypatch):
    tmp_home = tmp_path / "isolated_home"
    proj = tmp_path / "standalone_paper"
    proj.mkdir()

    ms = proj / "manuscript.md"
    ms.write_text(
        "# Introduction\n\n"
        "Urban flood risk is rising globally (Smith, 2023).\n\n"
        "# Theory\n\n"
        "Protection motivation theory explains household adaptation (Rogers, 1983).\n\n"
        "# Methods\n\n"
        "We implemented the SWAT hydrological model (Arnold, 2012).\n\n"
        "# Data\n\n"
        "Daily precipitation came from the ERA5 dataset (Hersbach, 2020).\n\n"
        "# Results\n\n"
        "Our accuracy is consistent with prior findings reported that CNN outperforms (Lee, 2022).\n\n"
        "# Limitations\n\n"
        "However, this approach fails to capture extreme tail bias (Jones, 2021).\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Global urban flood exposure. Nature Climate. 10.1000/smith-2023\n"
        "[2] Rogers, R. (1983). Cognitive and physiological processes in protection motivation theory. J. Psych. 10.1000/rogers-1983\n"
        "[3] Arnold, J. (2012). SWAT model use and calibration. Trans. ASABE. 10.1000/arnold-2012\n"
        "[4] Hersbach, H. (2020). The ERA5 global reanalysis. QJRMS. 10.1000/hersbach-2020\n"
        "[5] Lee, K. (2022). Deep learning flood baselines. Water Resour. Res. 10.1000/lee-2022\n"
        "[6] Jones, M. (2021). Tail bias in flood surrogates. Hydrol. Earth Syst. Sci. 10.1000/jones-2021\n",
        encoding="utf-8",
    )

    enrichment_pkt = proj / "enrichment.json"
    enrichment_pkt.write_text(
        json.dumps({
            "assessments": [
                {
                    "occurrence_id": "occ-1",
                    "verdict": "supported",
                    "cited_aspect": "Global urban flood exposure growth trend",
                },
                {
                    "occurrence_id": "occ-2",
                    "verdict": "supported",
                    "cited_aspect": "Coping appraisal mechanism in Protection Motivation Theory",
                },
            ]
        }),
        encoding="utf-8",
    )

    env = _isolated_env(tmp_home, no_zotero=True)

    # CLI verify-citations with --write-local
    res_v = _run_cli(
        [
            "context", "verify-citations",
            "--project", str(proj),
            "--manuscript", str(ms),
            "--enrich-from", str(enrichment_pkt),
            "--write-local",
            "--json",
        ],
        cwd=proj,
        env=env,
    )
    assert res_v.returncode == 0, res_v.stderr
    payload = json.loads(res_v.stdout)
    assert payload["ok"] is True
    assert payload["backends"]["zotero"]["available"] is False
    assert payload["backends"]["zotero"]["reason"] == "disabled"
    assert payload["backends"]["obsidian"]["available"] is False

    # All 6 categories + non-empty cited_aspect
    cats = {o["category"] for o in payload["occurrences"]}
    assert cats == set(CITATION_CATEGORIES)
    assert all(o.get("cited_aspect") for o in payload["occurrences"])

    # .paper/ artifacts written inside project only
    audit_yml_p = proj / ".paper" / "citation_audit.yml"
    audit_md_p = proj / ".paper" / "citation_audit.md"
    audit_bib_p = proj / ".paper" / "manuscript_citations.bib"
    assert audit_yml_p.is_file()
    assert audit_md_p.is_file()
    assert audit_bib_p.is_file()
    assert not (proj / "manuscripts").exists()

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    audit_data = yaml.safe_load(audit_yml_p.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(audit_data)

    md_text = audit_md_p.read_text(encoding="utf-8")
    for cat in CITATION_CATEGORIES:
        assert f"### {cat} (1)" in md_text
    assert "Global urban flood exposure growth trend" in md_text

    bib_text = audit_bib_p.read_text(encoding="utf-8")
    assert "10.1000/smith-2023" in bib_text
    assert "10.1000/jones-2021" in bib_text

    # Clean errors for --zotero require / --obsidian require
    err_z = _run_cli(
        [
            "context", "verify-citations",
            "--project", str(proj),
            "--manuscript", str(ms),
            "--zotero", "require",
            "--json",
        ],
        cwd=proj,
        env=env,
    )
    assert err_z.returncode == 1
    err_z_json = json.loads(err_z.stdout)
    assert err_z_json["ok"] is False
    assert "Zotero" in err_z_json["error"]

    err_o = _run_cli(
        [
            "context", "verify-citations",
            "--project", str(proj),
            "--manuscript", str(ms),
            "--obsidian", "require",
            "--json",
        ],
        cwd=proj,
        env=env,
    )
    assert err_o.returncode == 1
    err_o_json = json.loads(err_o.stdout)
    assert err_o_json["ok"] is False
    assert "Obsidian" in err_o_json["error"]

    # Zero writes outside proj (tmp_home untouched)
    assert list(tmp_home.iterdir()) == []

    # MCP verify & sync in Mode 1
    monkeypatch.setenv("RESEARCH_HUB_NO_ZOTERO", "1")
    t_verify = getattr(_get_mcp_tool(mcp_server.mcp, "verify_manuscript_citations"), "fn")
    t_sync = getattr(_get_mcp_tool(mcp_server.mcp, "sync_manuscript_citations"), "fn")
    mcp_v = t_verify(project_root=str(proj), manuscript=str(ms), zotero_mode="off", obsidian_mode="off")
    assert mcp_v["ok"] is True
    assert mcp_v["summary"]["total_occurrences"] == 6
    mcp_s = t_sync(project_root=str(proj), manuscript=str(ms), zotero_mode="off", obsidian_mode="off")
    assert mcp_s["ok"] is True
    assert mcp_s["dry_run"] is True


# ---------------------------------------------------------------------------
# Mode 2: No Zotero, Temp Obsidian Vault (CLI end-to-end)
# ---------------------------------------------------------------------------

def test_e2e_mode2_obsidian_only_idempotent_stale_cleanup_and_clean_cli(tmp_path):
    tmp_home = tmp_path / "isolated_home"
    proj = tmp_path / "paper_repo"
    proj.mkdir()
    vault = tmp_path / "temp_obsidian_vault"
    (vault / "raw" / "hydrology").mkdir(parents=True)
    (vault / ".research_hub").mkdir(parents=True)

    existing_note = vault / "raw" / "hydrology" / "smith2023-urban-floods.md"
    existing_note.write_text(
        "---\n"
        'title: "Urban flood adaptation models"\n'
        "year: 2023\n"
        'doi: "10.1000/smith-2023"\n'
        "status: unread\n"
        "---\n\n"
        "## Personal Reading Notes\n\n"
        "Handwritten advisor comments that must survive all syncs.\n\n"
        "<!-- research-hub:citation-usage:unrelated-paper:start -->\n"
        "Kept unrelated manuscript block.\n"
        "<!-- research-hub:citation-usage:unrelated-paper:end -->\n",
        encoding="utf-8",
    )

    dropped_note = vault / "raw" / "hydrology" / "legacy2020-dropped.md"
    dropped_note.write_text(
        "---\n"
        'title: "Legacy dropped study"\n'
        "year: 2020\n"
        'doi: "10.1000/legacy-2020"\n'
        "status: cited\n"
        "---\n\n"
        "Personal note on legacy study.\n",
        encoding="utf-8",
    )

    ms = proj / "study.md"
    ms.write_text(
        "# Methods\n\n"
        "We calibrate using the urban flood model (Smith, 2023) and benchmark (Legacy, 2020).\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Urban flood adaptation models. J. Hydrol. 10.1000/smith-2023\n"
        "[2] Legacy, P. (2020). Legacy dropped study. Water. 10.1000/legacy-2020\n",
        encoding="utf-8",
    )

    enrichment_pkt = proj / "enrich.json"
    enrichment_pkt.write_text(
        json.dumps({
            "assessments": [
                {
                    "doi": "10.1000/smith-2023",
                    "category": "methodology_model",
                    "cited_aspect": "Urban drainage calibration protocol (Section 3)",
                    "verdict": "supported",
                }
            ],
            "candidate_additions": [
                {
                    "candidate_id": "cand-approved",
                    "target_section": "Discussion",
                    "target_claim": "Compare adaptive policy baselines",
                    "category": "empirical_comparison",
                    "cited_aspect": "Coastal policy benchmark comparison (Table 4)",
                    "rationale": "Found via OpenAlex deep search",
                    "title": "Coastal adaptation benchmark",
                    "authors": ["Wang, Lin"],
                    "year": 2024,
                    "venue": "Water Resources Research",
                    "doi": "10.1000/wang-2024",
                    "approved": False,
                },
                {
                    "candidate_id": "cand-unapproved",
                    "target_section": "Discussion",
                    "category": "background_framing",
                    "cited_aspect": "Unapproved background reference",
                    "title": "Unapproved background study",
                    "authors": ["Skip, S."],
                    "year": 2024,
                    "doi": "10.1000/skip-2024",
                    "approved": False,
                },
            ],
        }),
        encoding="utf-8",
    )

    env = _isolated_env(tmp_home, no_zotero=True)

    # Dry-run first
    dry_res = _run_cli(
        [
            "context", "sync-citations",
            "--project", str(proj),
            "--manuscript", str(ms),
            "--manuscript-slug", "hydro-study",
            "--zotero", "off",
            "--obsidian-vault", str(vault),
            "--enrich-from", str(enrichment_pkt),
            "--cluster", "hydrology",
            "--approve-candidates", "cand-approved",
            "--offline-trust-identifiers",
            "--dry-run",
            "--json",
        ],
        cwd=proj,
        env=env,
    )
    assert dry_res.returncode == 0, dry_res.stderr
    dry_json = json.loads(dry_res.stdout)
    assert dry_json["ok"] is True
    assert dry_json["dry_run"] is True
    assert not (vault / "manuscripts" / "hydro-study").exists()

    # Apply 1
    apply1 = _run_cli(
        [
            "context", "sync-citations",
            "--project", str(proj),
            "--manuscript", str(ms),
            "--manuscript-slug", "hydro-study",
            "--zotero", "off",
            "--obsidian-vault", str(vault),
            "--enrich-from", str(enrichment_pkt),
            "--cluster", "hydrology",
            "--approve-candidates", "cand-approved",
            "--offline-trust-identifiers",
            "--apply",
            "--json",
        ],
        cwd=proj,
        env=env,
    )
    assert apply1.returncode == 0, apply1.stderr
    a1_json = json.loads(apply1.stdout)
    assert a1_json["ok"] is True
    assert a1_json["dry_run"] is False

    cmap = vault / "manuscripts" / "hydro-study" / "00_citation_map.md"
    cbase = vault / "manuscripts" / "hydro-study" / "citations.base"
    assert cmap.is_file()
    assert cbase.is_file()

    cmap_text = cmap.read_text(encoding="utf-8")
    assert "[[smith2023-urban-floods|Urban flood adaptation models]]" in cmap_text
    assert "Urban drainage calibration protocol (Section 3)" in cmap_text
    assert "Coastal adaptation benchmark" in cmap_text
    assert "Unapproved background study" not in cmap_text

    base_yaml = yaml.safe_load(cbase.read_text(encoding="utf-8"))
    assert len(base_yaml["views"]) == 3

    smith_text = existing_note.read_text(encoding="utf-8")
    assert "status: cited" in smith_text
    assert "Handwritten advisor comments that must survive all syncs." in smith_text
    assert "Kept unrelated manuscript block." in smith_text
    assert "<!-- research-hub:citation-usage:hydro-study:start -->" in smith_text

    # Approved candidate note added in target cluster; unapproved NOT added
    hydro_notes = sorted((vault / "raw" / "hydrology").glob("*.md"))
    assert len(hydro_notes) == 3
    all_raw = "\n".join(p.read_text(encoding="utf-8") for p in hydro_notes)
    assert "10.1000/wang-2024" in all_raw
    assert "10.1000/skip-2024" not in all_raw

    # dedup_index.json refreshed with newly created Obsidian note
    dedup_path = vault / ".research_hub" / "dedup_index.json"
    assert dedup_path.is_file()
    from research_hub.dedup import DedupIndex

    dedup_after_1 = DedupIndex.load(dedup_path)
    wang_hits = dedup_after_1.lookup(doi="10.1000/wang-2024")
    assert len(wang_hits) == 1
    assert wang_hits[0].source == "obsidian"
    assert wang_hits[0].obsidian_path and Path(wang_hits[0].obsidian_path).is_file()

    # Apply 2 (idempotent -> 0 duplicates)
    apply2 = _run_cli(
        [
            "context", "sync-citations",
            "--project", str(proj),
            "--manuscript", str(ms),
            "--manuscript-slug", "hydro-study",
            "--zotero", "off",
            "--obsidian-vault", str(vault),
            "--enrich-from", str(enrichment_pkt),
            "--cluster", "hydrology",
            "--approve-candidates", "cand-approved",
            "--offline-trust-identifiers",
            "--apply",
            "--json",
        ],
        cwd=proj,
        env=env,
    )
    assert apply2.returncode == 0, apply2.stderr
    a2_json = json.loads(apply2.stdout)
    assert len(list((vault / "raw" / "hydrology").glob("*.md"))) == 3
    assert not any(act["action"] == "create_note" for act in a2_json["obsidian_actions"])
    assert all(
        act["action"] == "noop_note"
        for act in a2_json["obsidian_actions"]
        if act["action"] in {"create_note", "update_note", "noop_note"}
    )
    dedup_after_2 = DedupIndex.load(dedup_path)
    assert len(dedup_after_2.lookup(doi="10.1000/wang-2024")) == 1

    # Drop citation (Legacy, 2020) and re-run -> stale usage block stripped
    assert "<!-- research-hub:citation-usage:hydro-study:start -->" in dropped_note.read_text(encoding="utf-8")
    ms.write_text(
        "# Methods\n\n"
        "We calibrate using the urban flood model (Smith, 2023).\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Urban flood adaptation models. J. Hydrol. 10.1000/smith-2023\n",
        encoding="utf-8",
    )
    drop_res = _run_cli(
        [
            "context", "sync-citations",
            "--project", str(proj),
            "--manuscript", str(ms),
            "--manuscript-slug", "hydro-study",
            "--zotero", "off",
            "--obsidian-vault", str(vault),
            "--enrich-from", str(enrichment_pkt),
            "--cluster", "hydrology",
            "--approve-candidates", "cand-approved",
            "--offline-trust-identifiers",
            "--apply",
            "--json",
        ],
        cwd=proj,
        env=env,
    )
    assert drop_res.returncode == 0, drop_res.stderr
    dropped_after = dropped_note.read_text(encoding="utf-8")
    assert "<!-- research-hub:citation-usage:hydro-study:start -->" not in dropped_after
    assert "Personal note on legacy study." in dropped_after

    # --clean --apply removes managed blocks + manuscripts/<slug>/
    clean_res = _run_cli(
        [
            "context", "sync-citations",
            "--project", str(proj),
            "--manuscript-slug", "hydro-study",
            "--zotero", "off",
            "--obsidian-vault", str(vault),
            "--clean",
            "--apply",
            "--json",
        ],
        cwd=proj,
        env=env,
    )
    assert clean_res.returncode == 0, clean_res.stderr
    assert not (vault / "manuscripts" / "hydro-study").exists()
    smith_cleaned = existing_note.read_text(encoding="utf-8")
    assert "<!-- research-hub:citation-usage:hydro-study:start -->" not in smith_cleaned
    assert "Kept unrelated manuscript block." in smith_cleaned
    assert "Handwritten advisor comments that must survive all syncs." in smith_cleaned
    dedup_after_clean = DedupIndex.load(dedup_path)
    for mapping in (dedup_after_clean.doi_to_hits, dedup_after_clean.title_to_hits):
        for hits in mapping.values():
            for hit in hits:
                if hit.obsidian_path:
                    assert Path(hit.obsidian_path).is_file()
    assert list(tmp_home.iterdir()) == []


# ---------------------------------------------------------------------------
# Mode 3: Sandboxed Fake ZoteroDualClient, No Obsidian
# ---------------------------------------------------------------------------

def test_e2e_mode3_zotero_only_idempotent_fail_closed_and_clean(tmp_path):
    proj = tmp_path / "zot_only_paper"
    proj.mkdir()
    ms = proj / "manuscript.tex"
    ms.write_text(
        "\\section{Introduction}\n"
        "Prior work \\citep{doi_match2023} and \\citet{title_match2022} established baselines.\n"
        "New verified reference \\citep{new_ok2024} and bogus \\citep{fake_404_2025}.\n"
        "\\bibliography{refs}\n",
        encoding="utf-8",
    )
    (proj / "refs.bib").write_text(
        "@article{doi_match2023, title={Different Title Variant}, author={Smith, J.}, year={2023}, doi={HTTPS://DOI.ORG/10.1000/EXISTING-DOI}}\n"
        "@article{title_match2022, title={Coupled Human-Flood Modeling Framework}, author={Chen, Y.}, year={2022}}\n"
        "@article{new_ok2024, title={Verified Open Access Paper}, author={Lee, H.}, year={2024}, doi={10.1000/verified-2024}}\n"
        "@article{fake_404_2025, title={Hallucinated Paper}, author={Phantom, X.}, year={2025}, doi={10.9999/does-not-exist-404}}\n",
        encoding="utf-8",
    )

    zot = FakeZoteroDualClient(
        collections=[
            {"key": "COL_MS", "data": {"key": "COL_MS", "name": "manuscripts", "parentCollection": False}},
        ],
        items=[
            {
                "key": "ZEXIST_DOI",
                "data": {
                    "key": "ZEXIST_DOI",
                    "itemType": "journalArticle",
                    "title": "Original Library Title",
                    "date": "2023",
                    "DOI": "10.1000/existing-doi",
                    "tags": [{"tag": "user:keep"}],
                    "collections": [],
                },
            },
            {
                "key": "ZEXIST_TITLE",
                "data": {
                    "key": "ZEXIST_TITLE",
                    "itemType": "journalArticle",
                    "title": "Coupled Human-Flood Modeling Framework!",
                    "date": "2022-05-01",
                    "DOI": "",
                    "tags": [],
                    "collections": [],
                },
            },
        ],
        children={
            "ZEXIST_DOI": [
                {"key": "PDF_MAIN", "data": {"key": "PDF_MAIN", "itemType": "attachment", "contentType": "application/pdf"}},
                {"key": "USER_NOTE_1", "data": {"key": "USER_NOTE_1", "itemType": "note", "note": "<p>Handwritten Zotero note</p>", "tags": []}},
            ]
        },
    )

    enrichment = {
        "assessments": [
            {
                "cite_key": "doi_match2023",
                "category": "methodology_model",
                "cited_aspect": "Coupled hydrodynamic boundary condition (Eq. 2)",
                "verdict": "supported",
                "evidence_quote": "Boundary inflow is prescribed hourly.",
                "pdf_page": 7,
            }
        ],
        "candidate_additions": [
            {
                "candidate_id": "cand-zot-ok",
                "target_section": "Discussion",
                "target_claim": "Support resilience discussion",
                "category": "empirical_comparison",
                "cited_aspect": "Multi-city validation metrics (Table 3)",
                "title": "Multi-city Flood Validation",
                "authors": ["Wu, K."],
                "year": 2024,
                "doi": "10.1000/cand-ok-2024",
                "approved": True,
            },
            {
                "candidate_id": "cand-zot-404",
                "target_section": "Discussion",
                "category": "limitation_counterevidence",
                "cited_aspect": "Bogus 404 DOI candidate",
                "title": "Bogus 404 Candidate",
                "authors": ["Fake, Z."],
                "year": 2025,
                "doi": "10.9999/bogus-404",
                "approved": True,
            },
        ],
    }

    def _verify_online(doi="", **_kw):
        return doi in {"10.1000/verified-2024", "10.1000/cand-ok-2024"}

    # Apply 1
    res1 = sync_manuscript_citations(
        proj,
        manuscript=ms,
        manuscript_slug="flood-tex",
        zotero_client=zot,
        obsidian_mode="off",
        enrichment=enrichment,
        approve_candidates=["cand-zot-ok", "cand-zot-404"],
        verify_identifier_fn=_verify_online,
        apply=True,
    )
    assert res1["ok"] is True
    assert res1["dry_run"] is False
    assert res1["zotero_backup_reminder"] == ZOTERO_BACKUP_REMINDER
    assert res1["obsidian_actions"] == []

    # Fail-closed quarantine: fake_404_2025 & cand-zot-404 blocked
    q_ids = {q["ref_id"] for q in res1["quarantined_items"]}
    assert q_ids == {"fake_404_2025", "cand-zot-404"}
    assert len(zot.created_items) == 2  # only new_ok2024 + cand-zot-ok

    # Collections: Manuscripts reused case-insensitively, 1 sub-collection flood-tex
    assert sum(1 for c in zot.collections_db if c["data"]["name"].lower() == "manuscripts") == 1
    sub_colls = [c for c in zot.collections_db if c["data"]["name"] == "flood-tex"]
    assert len(sub_colls) == 1
    assert sub_colls[0]["data"]["parentCollection"] == "COL_MS"

    # Existing items reused with minimal rh:* tags + user:keep preserved
    z1_tags = {t["tag"] for t in zot.item("ZEXIST_DOI")["data"]["tags"]}
    # A linked PDF key without readable text cannot corroborate the proposed quote.
    assert "rh:cite:supported" not in z1_tags
    assert {"user:keep", "rh:ms:flood-tex", "rh:cite:unverified_no_fulltext", "rh:role:methodology_model"} <= z1_tags
    assert sub_colls[0]["key"] in zot.item("ZEXIST_DOI")["data"]["collections"]
    assert sub_colls[0]["key"] in zot.item("ZEXIST_TITLE")["data"]["collections"]

    # Single owned replaceable child note + PDF deep link + unrelated user note untouched
    z1_notes = [c for c in zot.children_db["ZEXIST_DOI"] if c["data"]["itemType"] == "note"]
    assert len(z1_notes) == 2
    owned = [n for n in z1_notes if any(t["tag"] == "research-hub:citation-audit:flood-tex:v1" for t in n["data"]["tags"])]
    assert len(owned) == 1
    owned_html = owned[0]["data"]["note"]
    assert "Coupled hydrodynamic boundary condition (Eq. 2)" in owned_html
    assert "Boundary inflow is prescribed hourly." in owned_html
    assert "zotero://open-pdf/library/items/PDF_MAIN?page=7" in owned_html

    # Apply 2 -> complete noop
    snap_items = len(zot.created_items)
    snap_notes = len(zot.created_notes)
    snap_colls = len(zot.created_collections)
    snap_updates = len(zot.updated_items)

    res2 = sync_manuscript_citations(
        proj,
        manuscript=ms,
        manuscript_slug="flood-tex",
        zotero_client=zot,
        obsidian_mode="off",
        enrichment=enrichment,
        approve_candidates=["cand-zot-ok", "cand-zot-404"],
        verify_identifier_fn=_verify_online,
        apply=True,
    )
    assert res2["ok"] is True
    assert len(zot.created_items) == snap_items
    assert len(zot.created_notes) == snap_notes
    assert len(zot.created_collections) == snap_colls
    assert len(zot.updated_items) == snap_updates
    assert all(a["action"] == "noop_note" for a in res2["zotero_actions"])

    # --clean --apply trashes only owned child notes and removes rh:ms:<slug>
    cleaned = sync_manuscript_citations(
        proj,
        manuscript_slug="flood-tex",
        zotero_client=zot,
        obsidian_mode="off",
        clean=True,
        apply=True,
    )
    assert cleaned["ok"] is True
    remaining_notes = [c for c in zot.children_db["ZEXIST_DOI"] if c["data"]["itemType"] == "note"]
    assert [n["key"] for n in remaining_notes] == ["USER_NOTE_1"]
    assert "USER_NOTE_1" not in zot.deleted_keys
    assert "rh:ms:flood-tex" not in {t["tag"] for t in zot.item("ZEXIST_DOI")["data"]["tags"]}
    assert "user:keep" in {t["tag"] for t in zot.item("ZEXIST_DOI")["data"]["tags"]}


# ---------------------------------------------------------------------------
# Mode 4: Full Stack (Fake ZoteroDualClient + Temp Obsidian Vault + MCP)
# ---------------------------------------------------------------------------

def test_e2e_mode4_fullstack_crosslinks_and_quote_downgrade_via_mcp(tmp_path, monkeypatch):
    vault = tmp_path / "fullstack_vault"
    (vault / "raw" / "urban").mkdir(parents=True)
    obs_note = vault / "raw" / "urban" / "smith2023-flood-surrogate.md"
    obs_note.write_text(
        "---\n"
        'title: "Fast Flood Surrogate"\n'
        "year: 2023\n"
        'doi: "10.1000/smith-surrogate"\n'
        "zotero-key: ZSURR1\n"
        "status: reading\n"
        "---\n\n"
        "## Key Findings\n\n"
        "The surrogate reduced runtime by 94% while maintaining NSE above 0.91 across 120 basins.\n",
        encoding="utf-8",
    )

    ms = vault / "paper.md"
    ms.write_text(
        "# Results\n\n"
        "The surrogate accelerates inference (Smith, 2023) but accuracy varies (Smith, 2023).\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Fast Flood Surrogate. J. Hydrol. 10.1000/smith-surrogate\n",
        encoding="utf-8",
    )

    zot = FakeZoteroDualClient(
        items=[
            {
                "key": "ZSURR1",
                "data": {
                    "key": "ZSURR1",
                    "itemType": "journalArticle",
                    "title": "Fast Flood Surrogate",
                    "date": "2023",
                    "DOI": "10.1000/smith-surrogate",
                    "tags": [],
                    "collections": [],
                },
            }
        ],
        children={
            "ZSURR1": [
                {"key": "PDF_SURR", "data": {"key": "PDF_SURR", "itemType": "attachment", "contentType": "application/pdf"}}
            ]
        },
    )

    enrichment = {
        "assessments": [
            {
                "occurrence_id": "occ-1",
                "category": "empirical_comparison",
                "cited_aspect": "94% runtime reduction and NSE > 0.91",
                "verdict": "supported",
                "evidence_quote": "reduced runtime by 94% while maintaining NSE above 0.91 across 120 basins",
                "pdf_page": 4,
            },
            {
                "occurrence_id": "occ-2",
                "category": "limitation_counterevidence",
                "cited_aspect": "Fabricated claim check",
                "verdict": "supported",
                "evidence_quote": "This hallucinated sentence never appeared in Smith 2023",
                "pdf_page": 12,
            },
        ]
    }
    enrich_path = vault / "enrich.json"
    enrich_path.write_text(json.dumps(enrichment), encoding="utf-8")

    # Sandbox MCP Zotero credential discovery to injected FakeZoteroDualClient
    monkeypatch.delenv("RESEARCH_HUB_NO_ZOTERO", raising=False)
    monkeypatch.setattr("research_hub.zotero.client._load_credentials", lambda: ("sandbox-key", "777777", "user"))
    monkeypatch.setattr("research_hub.zotero.client.ZoteroDualClient", lambda *a, **kw: zot)

    fn_verify = getattr(_get_mcp_tool(mcp_server.mcp, "verify_manuscript_citations"), "fn")
    fn_sync = getattr(_get_mcp_tool(mcp_server.mcp, "sync_manuscript_citations"), "fn")

    v_res = fn_verify(
        project_root=str(vault),
        manuscript=str(ms),
        enrichment=str(enrich_path),
        write_local=True,
    )
    assert v_res["ok"] is True
    assert v_res["summary"]["quote_warnings"] == 1
    occ1, occ2 = v_res["occurrences"]
    assert occ1["verdict"] == "supported"
    assert occ1["quote_verified"] is True
    assert occ2["quote_verified"] is False
    assert occ2["verdict"] == "nuance_needed"

    s_res = fn_sync(
        project_root=str(vault),
        manuscript=str(ms),
        manuscript_slug="surrogate-ms",
        enrichment=str(enrich_path),
        apply=True,
    )
    assert s_res["ok"] is True
    assert s_res["dry_run"] is False

    # Cross-linked Obsidian citation map & note
    cmap_text = (vault / "manuscripts" / "surrogate-ms" / "00_citation_map.md").read_text(encoding="utf-8")
    assert "[[smith2023-flood-surrogate|Fast Flood Surrogate]]" in cmap_text
    assert "zotero://select/library/items/ZSURR1" in cmap_text
    assert "zotero://open-pdf/library/items/PDF_SURR?page=4" in cmap_text

    obs_updated = obs_note.read_text(encoding="utf-8")
    assert "zotero-key: ZSURR1" in obs_updated
    assert "status: cited" in obs_updated
    assert "zotero://select/library/items/ZSURR1" in obs_updated
    assert "zotero://open-pdf/library/items/PDF_SURR?page=4" in obs_updated

    # Cross-linked Zotero owned note reflects downgraded nuance_needed verdict
    z_notes = zot.children_db["ZSURR1"]
    owned = [n for n in z_notes if n["data"]["itemType"] == "note"]
    assert len(owned) == 1
    assert "nuance_needed" in owned[0]["data"]["note"]
    assert "zotero://open-pdf/library/items/PDF_SURR?page=4" in owned[0]["data"]["note"]


def test_e2e_cli_omitting_project_uses_cwd_never_global_hub_vault(tmp_path):
    """Omitting --project on CLI must resolve cwd and never leak into global config.json vault."""
    tmp_home = tmp_path / "home_with_global_vault"
    global_vault = tmp_home / "global_vault"
    (global_vault / "raw" / "existing").mkdir(parents=True)
    global_note = global_vault / "raw" / "existing" / "smith2023-global.md"
    global_note_orig = (
        "---\n"
        'title: "Global Vault Study"\n'
        "year: 2023\n"
        'doi: "10.1000/global-smith-2023"\n'
        "status: unread\n"
        "---\n\n"
        "Global vault note must never be touched.\n"
    )
    global_note.write_text(global_note_orig, encoding="utf-8")

    cfg_path = tmp_home / "global_config.json"
    cfg_path.write_text(
        json.dumps({"knowledge_base": {"root": str(global_vault)}}),
        encoding="utf-8",
    )

    cwd_proj = tmp_path / "standalone_cwd"
    cwd_proj.mkdir()
    ms = cwd_proj / "draft.md"
    ms.write_text(
        "# Introduction\n\n"
        "Standalone citation (Smith, 2023).\n\n"
        "# References\n\n"
        "[1] Smith, J. (2023). Global Vault Study. Hydrology. 10.1000/global-smith-2023\n",
        encoding="utf-8",
    )

    env = _isolated_env(tmp_home, no_zotero=True)
    env["RESEARCH_HUB_CONFIG"] = str(cfg_path)

    res_v = _run_cli(
        [
            "context", "verify-citations",
            "--manuscript", str(ms),
            "--write-local",
            "--json",
        ],
        cwd=cwd_proj,
        env=env,
    )
    assert res_v.returncode == 0, res_v.stderr
    v_json = json.loads(res_v.stdout)
    assert v_json["ok"] is True
    assert Path(v_json["project_root"]).resolve() == cwd_proj.resolve()
    assert v_json["backends"]["obsidian"]["available"] is False
    assert v_json["summary"]["obsidian_matched"] == 0
    assert (cwd_proj / ".paper" / "citation_audit.yml").is_file()

    res_s = _run_cli(
        [
            "context", "sync-citations",
            "--manuscript", str(ms),
            "--apply",
            "--json",
        ],
        cwd=cwd_proj,
        env=env,
    )
    assert res_s.returncode == 0, res_s.stderr
    s_json = json.loads(res_s.stdout)
    assert s_json["ok"] is True
    assert s_json["backends"]["obsidian"]["available"] is False
    assert s_json["obsidian_actions"] == []

    # Global vault remains 100% untouched
    assert global_note.read_text(encoding="utf-8") == global_note_orig
    assert not (global_vault / "manuscripts").exists()
    assert not (global_vault / ".paper").exists()
