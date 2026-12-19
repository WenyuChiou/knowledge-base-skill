"""Read-only workspace analytics and bibliography formatting shared by MCP and REST."""

from __future__ import annotations

import json
import re
from typing import Any

from .core import Workspace, WorkspaceError, resolve_reading_scope

SUPPORTED_CITATION_FORMATS = ("bibtex", "ris", "apa", "pandoc")
CURATION_OVERLAY_FIELDS = (
    "category",
    "year",
    "authors",
    "venue",
    "relevance",
    "summary",
    "tags",
    "doi",
    "archived",
)
_FULL_SCOPES = frozenset({"full-text", "fulltext", "full"})
_ABSTRACT_SCOPES = frozenset(
    {"abstract", "abstract-only", "abstract-snippet", "selected-sections", "partial-body", "excerpt"}
)
_METADATA_SCOPES = frozenset({"metadata", "metadata-only", "note-metadata", "title-only"})


def _text(value: Any) -> str:
    return str(value) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def _curated_sources(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    curations_by_source: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.get("kind") == "source_curation" and isinstance(rec.get("data"), dict):
            sid = _text(rec["data"].get("source_id")).strip()
            if sid:
                prev = dict(curations_by_source.get(sid, {}))
                for field in CURATION_OVERLAY_FIELDS:
                    if field in rec["data"]:
                        prev[field] = rec["data"][field]
                curations_by_source[sid] = prev

    out: list[dict[str, Any]] = []
    for rec in records:
        if rec.get("kind") != "source" or not isinstance(rec.get("data"), dict):
            continue
        overlay = curations_by_source.get(rec["id"])
        if overlay:
            merged_data = {**rec["data"], **overlay}
            if "category" in overlay and not _text(overlay.get("category")).strip():
                merged_data["sub_category"] = ""
            if "venue" in overlay and not _text(overlay.get("venue")).strip():
                merged_data["journal"] = ""
            if "tags" in overlay:
                merged_data["labels"] = []
            out.append({**rec, "data": merged_data})
        else:
            out.append(rec)
    return out


def _latest_screenings(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.get("kind") == "screening" and isinstance(rec.get("data"), dict):
            sid = _text(rec["data"].get("source_id")).strip()
            if sid:
                latest[sid] = rec["data"]
    return latest


def _effective_decision(source: dict[str, Any], screening_map: dict[str, dict[str, Any]]) -> str:
    entry = screening_map.get(source["id"])
    if entry:
        dec = entry.get("decision")
        rationale = entry.get("rationale")
        if dec in {"include", "exclude"} and isinstance(rationale, str) and rationale.strip():
            return dec
    return "unscreened"


def _scope_tone(data: dict[str, Any]) -> str:
    scope = resolve_reading_scope(data).strip().lower()
    if scope == "full-text":
        return "full"
    if scope in _ABSTRACT_SCOPES:
        return "abstract"
    if scope in _METADATA_SCOPES:
        return "metadata"
    return "unknown"


def _has_summary_or_abstract(source: dict[str, Any]) -> bool:
    data = source.get("data") or {}
    return bool(_text(data.get("summary")).strip() or _text(data.get("abstract")).strip())


def _author_list(raw: Any) -> list[str]:
    if isinstance(raw, str):
        return [raw.strip()] if raw.strip() else []
    if not isinstance(raw, list):
        return []
    names: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            names.append(item.strip())
        elif isinstance(item, dict):
            direct = _text(item.get("name")).strip()
            if direct:
                names.append(direct)
            else:
                parts = [_text(item.get("family")).strip(), _text(item.get("given")).strip()]
                joined = ", ".join(p for p in parts if p)
                if joined:
                    names.append(joined)
    return names


def _read_records_and_revision(workspace: Workspace, project_id: str) -> tuple[list[dict[str, Any]], str]:
    """Read project records and revision digest in a single explicit SQLite read transaction."""
    workspace.project(project_id)
    with workspace.db() as db:
        db.execute("BEGIN DEFERRED")
        try:
            return workspace._records_from_db(db, project_id), workspace._project_revision_from_db(db, project_id)
        finally:
            if db.in_transaction:
                db.rollback()


def _collapse_line(value: str) -> str:
    return re.sub(r"[\r\n\x85\u2028\u2029]+", " ", value).strip()


def _cite_key_map(sources: list[dict[str, Any]]) -> dict[str, str]:
    used_keys: set[str] = set()
    keys: dict[str, str] = {}
    for rec in sources:
        data = rec.get("data") or {}
        authors = _author_list(data.get("authors"))
        first_author = authors[0] if authors else "unknown"
        name_parts = first_author.split(",")[0].split()
        surname = name_parts[-1] if name_parts else "unknown"
        stem = re.sub(r"[^a-z0-9]", "", surname.lower()) or "ref"
        year_digits = re.sub(r"[^0-9]", "", _text(data.get("year")))
        yr = year_digits[:4] if len(year_digits) >= 4 else "nd"
        title_words = re.findall(r"[a-z0-9]+", _text(data.get("title")).lower())
        keyword = next((w for w in title_words if len(w) > 2), title_words[0] if title_words else "work")
        base = f"{stem}{yr}{keyword}"
        candidate = base
        idx = 1
        while candidate in used_keys:
            if idx <= 26:
                candidate = f"{base}{chr(ord('a') + idx - 1)}"
            else:
                candidate = f"{base}_{idx}"
            idx += 1
        used_keys.add(candidate)
        keys[rec["id"]] = candidate
    return keys


def compute_project_blind_spots(workspace: Workspace, project_id: str) -> dict[str, Any]:
    """Compute reading-depth, single-source, uncited-included, and metadata blind spots."""
    records, revision = _read_records_and_revision(workspace, project_id)
    curated = _curated_sources(records)
    active = [r for r in curated if (r.get("data") or {}).get("archived") is not True]
    screening_map = _latest_screenings(records)
    source_by_id = {r["id"]: r for r in active if _effective_decision(r, screening_map) != "exclude"}
    claims = [r for r in records if r.get("kind") == "claim"]

    included = [r for r in active if _effective_decision(r, screening_map) == "include"]
    unlinked_claims: list[str] = []
    abstract_only_claims: list[str] = []
    single_source_claims: list[str] = []
    cited_ids: set[str] = set()

    for claim in claims:
        raw_ids = (claim.get("data") or {}).get("source_ids") or []
        ids = list(dict.fromkeys(_text(v).strip() for v in raw_ids if _text(v).strip()))
        linked = [source_by_id[sid] for sid in ids if sid in source_by_id]
        cited_ids.update(ids)
        if not linked:
            unlinked_claims.append(claim["id"])
            continue
        if len(linked) == 1:
            single_source_claims.append(claim["id"])
        if not any(_scope_tone(s.get("data") or {}) == "full" for s in linked):
            abstract_only_claims.append(claim["id"])

    uncited_included = [r["id"] for r in included if r["id"] not in cited_ids]
    metadata_gaps = [
        r["id"]
        for r in included
        if not _has_summary_or_abstract(r) or not _text((r.get("data") or {}).get("doi")).strip()
    ]

    robustness_score = 0
    if claims:
        # Match the web blind-spot indicator. This measures coverage, not claim validity.
        r_unlinked = len(unlinked_claims) / len(claims)
        r_abstract = len(abstract_only_claims) / len(claims)
        r_single = len(single_source_claims) / len(claims)
        r_uncited = len(uncited_included) / len(included) if included else 0.0
        r_meta = len(metadata_gaps) / len(included) if included else 0.0
        penalty = r_unlinked * 65 + r_abstract * 35 + r_single * 20 + r_uncited * 25 + r_meta * 20
        # Round positive halves up like Math.round in computeResearchBlindSpots.
        robustness_score = int(max(0, 100 - penalty) + 0.5)

    return {
        "ok": True,
        "project_id": project_id,
        "revision": revision,
        "total_active_sources": len(active),
        "included_source_count": len(included),
        "total_claims": len(claims),
        "robustness_score": robustness_score,
        "robustness_status": "assessed" if claims else "unassessed",
        "unlinked_claims": unlinked_claims,
        "abstract_only_claims": abstract_only_claims,
        "single_source_claims": single_source_claims,
        "uncited_included_sources": uncited_included,
        "metadata_gap_sources": metadata_gaps,
    }


def compute_project_flow_summary(workspace: Workspace, project_id: str) -> dict[str, Any]:
    """Compute 5-stage synthesis pipeline counts and PRISMA screening tallies."""
    records, revision = _read_records_and_revision(workspace, project_id)
    curated = _curated_sources(records)
    active = [r for r in curated if (r.get("data") or {}).get("archived") is not True]
    archived_count = len(curated) - len(active)
    screening_map = _latest_screenings(records)
    claims = [r for r in records if r.get("kind") == "claim"]
    outlines = [r for r in records if r.get("kind") == "outline"]

    cited_ids: set[str] = set()
    for claim in claims:
        for sid in (claim.get("data") or {}).get("source_ids") or []:
            text_id = _text(sid).strip()
            if text_id:
                cited_ids.add(text_id)

    categories: dict[str, int] = {}
    decision_counts = {"include": 0, "exclude": 0, "unscreened": 0}
    scope_counts = {"full": 0, "abstract": 0, "metadata": 0, "unknown": 0}
    included_full = 0
    reason_counts: dict[str, int] = {}

    for rec in active:
        data = rec.get("data") or {}
        cat = _text(data.get("category")).strip() or _text(data.get("sub_category")).strip() or "__unclassified__"
        categories[cat] = categories.get(cat, 0) + 1
        tone = _scope_tone(data)
        scope_counts[tone] += 1
        dec = _effective_decision(rec, screening_map)
        decision_counts[dec] += 1
        if dec == "include" and tone == "full":
            included_full += 1
        elif dec == "exclude":
            rationale = _text((screening_map.get(rec["id"]) or {}).get("rationale")).strip()
            if rationale:
                reason_counts[rationale] = reason_counts.get(rationale, 0) + 1

    cited_included = sum(
        1 for rec in active if _effective_decision(rec, screening_map) == "include" and rec["id"] in cited_ids
    )
    top_reasons = [
        {"rationale": r, "count": c}
        for r, c in sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    ]

    return {
        "ok": True,
        "project_id": project_id,
        "revision": revision,
        "prisma": {
            "total_active": len(active),
            "archived": archived_count,
            "decided": decision_counts["include"] + decision_counts["exclude"],
            "awaiting": decision_counts["unscreened"],
            "included": decision_counts["include"],
            "included_full_text": included_full,
            "excluded": decision_counts["exclude"],
            "cited_included": cited_included,
            "top_exclusion_rationales": top_reasons,
        },
        "stages": {
            "cohort": len(active),
            "topics": categories,
            "screening": decision_counts,
            "reading_scope": scope_counts,
            "claims_total": len(claims),
            "outline_sections": len(outlines),
        },
    }


_BIBTEX_SPECIAL: dict[str, str] = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "%": r"\%",
    "&": r"\&",
    "#": r"\#",
    "$": r"\$",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_BIBTEX_SPECIAL_RE = re.compile(r"[\\{}%&#$_~^]")


def _escape_bib(value: str) -> str:
    return _BIBTEX_SPECIAL_RE.sub(lambda m: _BIBTEX_SPECIAL[m.group(0)], _collapse_line(value))


def export_project_citations(
    workspace: Workspace,
    project_id: str,
    *,
    fmt: str = "bibtex",
    source_ids: list[str] | None = None,
    only_included: bool = False,
) -> dict[str, Any]:
    """Format curated project sources into BibTeX, RIS, APA, or Pandoc citation output."""
    if not isinstance(fmt, str) or fmt not in SUPPORTED_CITATION_FORMATS:
        raise WorkspaceError(
            f"Unsupported citation format {fmt!r}; choose one of {', '.join(SUPPORTED_CITATION_FORMATS)}",
            "invalid_request",
        )
    if source_ids is not None and (
        not isinstance(source_ids, list) or any(not isinstance(s, str) or not s.strip() for s in source_ids)
    ):
        raise WorkspaceError("source_ids must be a list of non-empty strings", "invalid_request")

    records, revision = _read_records_and_revision(workspace, project_id)
    curated = _curated_sources(records)
    active = [r for r in curated if (r.get("data") or {}).get("archived") is not True]
    screening_map = _latest_screenings(records)
    cite_keys = _cite_key_map(curated)

    selected = active
    if only_included:
        selected = [r for r in selected if _effective_decision(r, screening_map) == "include"]
    if source_ids is not None:
        wanted = set(s.strip() for s in source_ids)
        selected = [r for r in selected if r["id"] in wanted]

    out_keys: list[str] = []
    chunks: list[str] = []
    for rec in selected:
        data = rec.get("data") or {}
        key = cite_keys[rec["id"]]
        out_keys.append(key)
        title = _text(data.get("title")) or rec["id"]
        year = re.sub(r"[^0-9]", "", _text(data.get("year")))[:4]
        authors = _author_list(data.get("authors"))
        venue = _text(data.get("venue")) or _text(data.get("journal"))
        doi = _text(data.get("doi")).strip()

        if fmt == "bibtex":
            fields = [f"  title = {{{_escape_bib(title)}}}"]
            if authors:
                fields.append(f"  author = {{{_escape_bib(' and '.join(authors))}}}")
            if year:
                fields.append(f"  year = {{{year}}}")
            if venue:
                fields.append(f"  journal = {{{_escape_bib(venue)}}}")
            if doi:
                fields.append(f"  doi = {{{_escape_bib(doi)}}}")
            chunks.append(f"@article{{{key},\n" + ",\n".join(fields) + "\n}")
        elif fmt == "ris":
            lines = ["TY  - JOUR", f"ID  - {key}", f"TI  - {_collapse_line(title)}"]
            lines.extend(f"AU  - {_collapse_line(a)}" for a in authors if _collapse_line(a))
            if year:
                lines.append(f"PY  - {year}")
            if venue:
                lines.append(f"JO  - {_collapse_line(venue)}")
            if doi:
                lines.append(f"DO  - {_collapse_line(doi)}")
            lines.append("ER  -")
            chunks.append("\n".join(lines))
        elif fmt == "apa":
            clean_authors = [_collapse_line(a) for a in authors if _collapse_line(a)]
            who = ", ".join(clean_authors) if clean_authors else "Unknown author"
            yr_part = f"({year or 'n.d.'})"
            clean_doi = _collapse_line(doi)
            clean_venue = _collapse_line(venue)
            clean_title = _collapse_line(title)
            doi_part = f" https://doi.org/{clean_doi}" if clean_doi else ""
            venue_part = f" *{clean_venue}*." if clean_venue else ""
            chunks.append(f"{who} {yr_part}. {clean_title}.{venue_part}{doi_part}")
        else:
            chunks.append(f"[@{key}]")

    separator = "\n\n" if fmt in {"bibtex", "ris"} else ("\n" if fmt == "apa" else " ")
    return {
        "ok": True,
        "project_id": project_id,
        "format": fmt,
        "count": len(selected),
        "cite_keys": out_keys,
        "content": separator.join(chunks),
        "revision": revision,
        "untrusted_content_hint": True,
    }
