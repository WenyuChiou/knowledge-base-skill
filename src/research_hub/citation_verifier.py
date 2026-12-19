"""Manuscript citation extraction, verification, and 4-mode Zotero/Obsidian sync."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import html
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any, Callable
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

import yaml

try:
    from rapidfuzz import fuzz
except ImportError:  # pragma: no cover - rapidfuzz is a declared dependency
    from difflib import SequenceMatcher

    class _FuzzFallback:
        @staticmethod
        def token_set_ratio(left: str, right: str) -> float:
            return SequenceMatcher(None, left, right).ratio() * 100.0

    fuzz = _FuzzFallback()

from research_hub.dedup import DedupHit, DedupIndex, normalize_title_unicode
from research_hub.run_provenance import _has_any_linked_ancestor, _is_linked_node
from research_hub.security import ValidationError, atomic_write_text, safe_join, validate_slug
from research_hub.utils.doi import extract_arxiv_id, normalize_doi
from research_hub.zotero.doi_overrides import apply_doi_prefix_overrides
from research_hub.zotero.fetch import make_paper_slug

CITATION_CATEGORIES: tuple[str, ...] = (
    "background_framing",
    "theory_mechanism",
    "methodology_model",
    "data_benchmark",
    "empirical_comparison",
    "limitation_counterevidence",
)

VALID_VERDICTS: frozenset[str] = frozenset({
    "supported",
    "nuance_needed",
    "contradicted",
    "unverified_no_fulltext",
})

VALID_BACKEND_MODES: frozenset[str] = frozenset({"auto", "off", "require"})

MANUSCRIPT_EXTENSIONS: tuple[str, ...] = (".md", ".txt", ".tex", ".docx")

ZOTERO_BACKUP_REMINDER = (
    "Back up your Zotero library (File -> Export Library or copy zotero.sqlite) "
    "before applying Zotero citation writes."
)

_REF_SECTION_TITLES: frozenset[str] = frozenset({
    "references",
    "bibliography",
    "works cited",
    "reference list",
    "literature cited",
    "參考文獻",
    "参考文献",
})

_NON_AUTHOR_TOKENS: frozenset[str] = frozenset({
    "e.g", "eg", "i.e", "ie", "see", "cf", "fig", "figure", "table", "tab",
    "eq", "equation", "sec", "section", "ch", "chapter", "app", "appendix",
    "p", "pp", "vol", "no", "page", "pages", "model", "version", "ver",
    "step", "case", "jan", "january", "feb", "february", "mar", "march",
    "apr", "april", "may", "jun", "june", "jul", "july", "aug", "august",
    "sep", "sept", "september", "oct", "october", "nov", "november",
    "dec", "december", "et", "al", "and", "or", "in", "of", "the", "a", "an",
    "circa", "ca", "since", "until", "from", "between", "year", "years",
})

_PARTICLES: frozenset[str] = frozenset({
    "van", "von", "de", "del", "della", "di", "da", "do", "dos", "du",
    "la", "le", "el", "al", "st", "mac", "mc", "o", "den", "der", "ter", "ten",
})


@dataclass
class ZoteroBackendState:
    """Resolved Zotero backend availability and write capability."""

    available: bool
    mode: str
    write_capable: bool = False
    reason: str = ""
    client: Any = None
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "mode": self.mode,
            "write_capable": self.write_capable,
            "reason": self.reason,
            "error": self.error,
        }


@dataclass
class ObsidianBackendState:
    """Resolved Obsidian vault availability under strict isolation rules."""

    available: bool
    mode: str
    vault_root: Path | None = None
    reason: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "mode": self.mode,
            "vault_root": str(self.vault_root) if self.vault_root else None,
            "reason": self.reason,
            "error": self.error,
        }


@dataclass
class CitationBackends:
    """Combined 4-mode backend detection result."""

    ok: bool
    zotero: ZoteroBackendState
    obsidian: ObsidianBackendState
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "zotero": self.zotero.to_dict(),
            "obsidian": self.obsidian.to_dict(),
            "error": self.error,
        }


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slugify_stem(name: str) -> str:
    cleaned = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", cleaned).strip("-_").lower()
    if not cleaned:
        cleaned = "manuscript"
    if not cleaned[0].isalnum():
        cleaned = f"ms-{cleaned}"
    cleaned = cleaned[:64].strip("-_") or "manuscript"
    return validate_slug(cleaned, field="manuscript_slug")


def _resolve_manuscript_slug(manuscript_path: Path | None, explicit_slug: str | None) -> str:
    if explicit_slug is not None and str(explicit_slug).strip():
        return validate_slug(str(explicit_slug).strip(), field="manuscript_slug")
    if manuscript_path is not None:
        return _slugify_stem(manuscript_path.stem)
    raise ValidationError("manuscript_slug or manuscript path is required")


def _is_truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def _detect_zotero_backend(
    *,
    zotero_mode: str,
    zotero_client: Any,
    cfg: Any,
) -> ZoteroBackendState:
    if zotero_mode == "off":
        return ZoteroBackendState(available=False, mode="off", reason="disabled")

    no_zotero_env = _is_truthy_env("RESEARCH_HUB_NO_ZOTERO")
    no_zotero_cfg = bool(getattr(cfg, "no_zotero", False)) if cfg is not None else False
    if no_zotero_env or no_zotero_cfg:
        if zotero_mode == "require":
            return ZoteroBackendState(
                available=False,
                mode="require",
                reason="disabled",
                error="Zotero is disabled via RESEARCH_HUB_NO_ZOTERO or config no_zotero=true.",
            )
        return ZoteroBackendState(available=False, mode=zotero_mode, reason="disabled")

    if zotero_client is not None:
        if hasattr(zotero_client, "api_key"):
            has_key = bool(getattr(zotero_client, "api_key", None))
            if hasattr(zotero_client, "user_id"):
                write_capable = has_key and bool(getattr(zotero_client, "user_id", None))
            elif hasattr(zotero_client, "library_id"):
                write_capable = has_key and bool(getattr(zotero_client, "library_id", None))
            else:
                write_capable = has_key
        else:
            write_capable = any(
                callable(getattr(zotero_client, m, None))
                for m in ("create_item", "create_items", "create_note", "add_tags")
            )
        return ZoteroBackendState(
            available=True,
            mode=zotero_mode,
            write_capable=write_capable,
            reason="injected_client",
            client=zotero_client,
        )

    try:
        from research_hub.zotero.client import ZoteroDualClient, _load_credentials, check_local_api

        api_key, library_id, _lib_type = _load_credentials()
    except Exception as exc:
        msg = f"Failed to inspect Zotero credentials: {exc}"
        if zotero_mode == "require":
            return ZoteroBackendState(available=False, mode="require", reason="error", error=msg)
        return ZoteroBackendState(available=False, mode=zotero_mode, reason="not_configured")

    write_capable = bool(api_key and library_id)
    local_only = False
    if not write_capable:
        if library_id:
            try:
                local_only = bool(check_local_api(library_id=library_id))
            except Exception:
                local_only = False
        if not local_only:
            if zotero_mode == "require":
                return ZoteroBackendState(
                    available=False,
                    mode="require",
                    reason="not_configured",
                    error="Zotero credentials are not configured (missing ZOTERO_API_KEY / ZOTERO_LIBRARY_ID).",
                )
            return ZoteroBackendState(available=False, mode=zotero_mode, reason="not_configured")

    try:
        sig = inspect.signature(ZoteroDualClient)
        if "require_web" in sig.parameters:
            client = ZoteroDualClient(require_web=False)
        else:
            client = ZoteroDualClient()
    except Exception as exc:
        msg = f"Failed to initialize Zotero client: {exc}"
        if zotero_mode == "require":
            return ZoteroBackendState(available=False, mode="require", reason="error", error=msg)
        return ZoteroBackendState(available=False, mode=zotero_mode, reason="not_configured")

    return ZoteroBackendState(
        available=True,
        mode=zotero_mode,
        write_capable=write_capable,
        reason="credentials" if write_capable else "local_api",
        client=client,
    )


def _detect_obsidian_backend(
    project_root: Path,
    *,
    obsidian_mode: str,
    obsidian_vault: Path | str | None,
) -> ObsidianBackendState:
    if obsidian_mode == "off":
        return ObsidianBackendState(available=False, mode="off", reason="disabled")

    if obsidian_vault is not None and str(obsidian_vault).strip():
        raw_vault = Path(obsidian_vault).expanduser()
        if _has_any_linked_ancestor(raw_vault) or _is_linked_node(raw_vault):
            return ObsidianBackendState(
                available=False,
                mode=obsidian_mode,
                reason="unsafe_path",
                error=f"Explicit Obsidian vault must not be or traverse a symlink/junction: {raw_vault}",
            )
        if not raw_vault.exists() or not raw_vault.is_dir():
            return ObsidianBackendState(
                available=False,
                mode=obsidian_mode,
                reason="not_found",
                error=f"Explicit Obsidian vault directory does not exist: {raw_vault}",
            )
        return ObsidianBackendState(
            available=True,
            mode=obsidian_mode,
            vault_root=raw_vault.resolve(),
            reason="explicit_vault",
        )

    raw_dir = project_root / "raw"
    obs_dir = project_root / ".obsidian"
    has_raw = raw_dir.is_dir() and not _is_linked_node(raw_dir)
    has_obs = obs_dir.is_dir() and not _is_linked_node(obs_dir)
    if has_raw or has_obs:
        return ObsidianBackendState(
            available=True,
            mode=obsidian_mode,
            vault_root=project_root.resolve(),
            reason="project_vault",
        )

    if obsidian_mode == "require":
        return ObsidianBackendState(
            available=False,
            mode="require",
            reason="not_configured",
            error=(
                "Obsidian vault not found for project (strict isolation: pass --obsidian-vault "
                "or run in a vault directory containing raw/ or .obsidian/)."
            ),
        )
    return ObsidianBackendState(available=False, mode=obsidian_mode, reason="not_configured")


def detect_citation_backends(
    project_root: Path | str,
    *,
    zotero_mode: str = "auto",
    obsidian_mode: str = "auto",
    obsidian_vault: Path | str | None = None,
    zotero_client: Any = None,
    cfg: Any = None,
) -> CitationBackends:
    """Detect Zotero and Obsidian availability without falling back to global vaults."""
    if zotero_mode not in VALID_BACKEND_MODES:
        err = f"Invalid zotero_mode={zotero_mode!r}; expected one of {sorted(VALID_BACKEND_MODES)}"
        return CitationBackends(
            ok=False,
            zotero=ZoteroBackendState(available=False, mode=zotero_mode, reason="invalid", error=err),
            obsidian=ObsidianBackendState(available=False, mode=obsidian_mode, reason="skipped"),
            error=err,
        )
    if obsidian_mode not in VALID_BACKEND_MODES:
        err = f"Invalid obsidian_mode={obsidian_mode!r}; expected one of {sorted(VALID_BACKEND_MODES)}"
        return CitationBackends(
            ok=False,
            zotero=ZoteroBackendState(available=False, mode=zotero_mode, reason="skipped"),
            obsidian=ObsidianBackendState(available=False, mode=obsidian_mode, reason="invalid", error=err),
            error=err,
        )

    raw_root = Path(project_root).expanduser()
    if _has_any_linked_ancestor(raw_root) or _is_linked_node(raw_root):
        err = f"Project root must not be or traverse a symlink/junction: {raw_root}"
        return CitationBackends(
            ok=False,
            zotero=ZoteroBackendState(available=False, mode=zotero_mode, reason="unsafe_root"),
            obsidian=ObsidianBackendState(available=False, mode=obsidian_mode, reason="unsafe_root"),
            error=err,
        )
    if not raw_root.exists() or not raw_root.is_dir():
        err = f"Project root does not exist or is not a directory: {raw_root}"
        return CitationBackends(
            ok=False,
            zotero=ZoteroBackendState(available=False, mode=zotero_mode, reason="missing_root"),
            obsidian=ObsidianBackendState(available=False, mode=obsidian_mode, reason="missing_root"),
            error=err,
        )

    root_resolved = raw_root.resolve()
    zot_state = _detect_zotero_backend(zotero_mode=zotero_mode, zotero_client=zotero_client, cfg=cfg)
    obs_state = _detect_obsidian_backend(
        root_resolved,
        obsidian_mode=obsidian_mode,
        obsidian_vault=obsidian_vault,
    )
    errors = [e for e in (zot_state.error, obs_state.error) if e]
    return CitationBackends(
        ok=not errors,
        zotero=zot_state,
        obsidian=obs_state,
        error="; ".join(errors),
    )


# ---------------------------------------------------------------------------
# Manuscript & Bibliography Extraction
# ---------------------------------------------------------------------------

def _is_ref_heading(heading: str) -> bool:
    norm = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", heading.strip()).strip(" :：.-").lower()
    return norm in _REF_SECTION_TITLES


def _strip_tex_comments(text: str) -> str:
    out_lines: list[str] = []
    for line in text.splitlines():
        buf: list[str] = []
        escaped = False
        for ch in line:
            if escaped:
                buf.append(ch)
                escaped = False
                continue
            if ch == "\\":
                buf.append(ch)
                escaped = True
                continue
            if ch == "%":
                break
            buf.append(ch)
        out_lines.append("".join(buf))
    return "\n".join(out_lines)


def _strip_md_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    match = re.match(r"^---\r?\n.*?\r?\n---\r?\n?", text, re.DOTALL)
    return text[match.end():] if match else text


def _docx_paragraph_text(elem: ET.Element, w_ns: str) -> str:
    del_tag = f"{{{w_ns}}}del"
    del_text_tag = f"{{{w_ns}}}delText"
    t_tag = f"{{{w_ns}}}t"
    tab_tag = f"{{{w_ns}}}tab"
    br_tag = f"{{{w_ns}}}br"
    cr_tag = f"{{{w_ns}}}cr"
    parts: list[str] = []

    def _walk(node: ET.Element) -> None:
        if node.tag in (del_tag, del_text_tag):
            return
        if node.tag == t_tag and node.text:
            parts.append(node.text)
        elif node.tag == tab_tag:
            parts.append(" ")
        elif node.tag in (br_tag, cr_tag):
            parts.append("\n")
        for child in node:
            _walk(child)

    _walk(elem)
    return "".join(parts)


_DOCX_MAX_ZIP_BYTES = 50 * 1024 * 1024
_DOCX_MAX_XML_BYTES = 32 * 1024 * 1024

_UNICODE_UPPER_CHARS = "".join(
    chr(cp)
    for cp in (*range(0x0041, 0x0250), *range(0x0370, 0x0500), *range(0x1E00, 0x1F00))
    if chr(cp).isupper()
)
_UC_CHAR_CLASS = f"[{_UNICODE_UPPER_CHARS}]"
_NAME_BODY_CLASS = r"[^\W\d_'.-]*"


def _extract_tex_heading_title(line: str) -> str | None:
    """Extract balanced {...} title from a LaTeX \\section/\\subsection/\\subsubsection line."""
    m = re.search(r"\\(?:sub){0,2}section\*?(?:\[[^\]]*\])?\s*\{", line)
    if not m:
        return None
    pos = m.end()
    n = len(line)
    depth = 1
    escaped = False
    while pos < n and depth > 0:
        ch = line[pos]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return line[m.end() : pos].strip()
        pos += 1
    return None


def _read_docx_blocks(path: Path) -> list[tuple[str, bool, str]]:
    """Return list of (text, is_heading, heading_text) blocks from word/document.xml."""
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    p_tag = f"{{{w_ns}}}p"
    p_pr_tag = f"{{{w_ns}}}pPr"
    p_style_tag = f"{{{w_ns}}}pStyle"
    val_attr = f"{{{w_ns}}}val"

    zip_size = path.stat().st_size
    if zip_size > _DOCX_MAX_ZIP_BYTES:
        raise ValueError(
            f"Unsafe .docx archive exceeds size limit ({zip_size} > {_DOCX_MAX_ZIP_BYTES} bytes): {path}"
        )

    with zipfile.ZipFile(path, "r") as zf:
        try:
            info = zf.getinfo("word/document.xml")
        except KeyError:
            raise ValueError(f"Invalid .docx (missing word/document.xml): {path}") from None
        if info.file_size > _DOCX_MAX_XML_BYTES:
            raise ValueError(
                f"Unsafe .docx: word/document.xml exceeds size limit "
                f"({info.file_size} > {_DOCX_MAX_XML_BYTES} bytes): {path}"
            )
        with zf.open(info, "r") as member:
            xml_bytes = member.read(_DOCX_MAX_XML_BYTES + 1)

    if len(xml_bytes) > _DOCX_MAX_XML_BYTES:
        raise ValueError(
            f"Unsafe .docx: word/document.xml exceeds size limit (> {_DOCX_MAX_XML_BYTES} bytes): {path}"
        )
    xml_upper = xml_bytes.upper()
    if b"<!DOCTYPE" in xml_upper or b"<!ENTITY" in xml_upper:
        raise ValueError(f"Unsafe XML declaration (DOCTYPE/ENTITY) in .docx: {path}")

    root = ET.fromstring(xml_bytes)
    blocks: list[tuple[str, bool, str]] = []
    for p in root.iter(p_tag):
        style_val = ""
        p_pr = p.find(p_pr_tag)
        if p_pr is not None:
            p_style = p_pr.find(p_style_tag)
            if p_style is not None:
                style_val = str(p_style.attrib.get(val_attr, "") or "")
        text = _docx_paragraph_text(p, w_ns).strip()
        if not text:
            continue
        is_heading = bool(re.match(r"^(?:heading|title|subtitle)\s*\d*$", style_val.strip(), re.IGNORECASE))
        if not is_heading and _is_ref_heading(text) and len(text) <= 40:
            is_heading = True
        blocks.append((text, is_heading, text if is_heading else ""))
    return blocks


def _read_text_blocks(text: str, fmt: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Return (body_blocks[(section, block_text)], ref_lines) for md/txt/tex."""
    if fmt == "md":
        text = _strip_md_frontmatter(text)
    elif fmt == "tex":
        text = _strip_tex_comments(text)

    body_blocks: list[tuple[str, str]] = []
    ref_lines: list[str] = []
    current_section = "Preamble"
    in_references = False
    para_buf: list[str] = []

    def _flush_para() -> None:
        if not para_buf:
            return
        joined = " ".join(part.strip() for part in para_buf if part.strip()).strip()
        para_buf.clear()
        if not joined:
            return
        if in_references:
            ref_lines.append(joined)
        else:
            body_blocks.append((current_section, joined))

    tex_bib_start_re = re.compile(r"\\begin\{thebibliography\}")
    tex_bib_end_re = re.compile(r"\\end\{thebibliography\}")
    md_heading_re = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
    txt_heading_re = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+)?([A-Z][A-Za-z0-9 &/\-:,]{2,60})$")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if fmt == "tex":
            if tex_bib_start_re.search(line):
                _flush_para()
                in_references = True
                current_section = "References"
                continue
            if tex_bib_end_re.search(line):
                _flush_para()
                in_references = False
                continue
            heading_title = _extract_tex_heading_title(line)
            if heading_title:
                _flush_para()
                plain_heading = re.sub(r"\\[A-Za-z]+\*?", "", heading_title).replace("{", "").replace("}", "").strip()
                if _is_ref_heading(heading_title) or _is_ref_heading(plain_heading):
                    in_references = True
                    current_section = heading_title
                else:
                    in_references = False
                    current_section = heading_title
                continue
            if in_references and line.startswith("\\bibitem"):
                _flush_para()
                para_buf.append(line)
                continue

        m_md_h = md_heading_re.match(line)
        if m_md_h and fmt in ("md", "txt"):
            _flush_para()
            heading_title = m_md_h.group(2).strip()
            if _is_ref_heading(heading_title):
                in_references = True
                current_section = heading_title
            else:
                in_references = False
                current_section = heading_title
            continue

        if fmt == "txt" and _is_ref_heading(line) and len(line) <= 48:
            _flush_para()
            in_references = True
            current_section = line
            continue

        if fmt == "txt" and not in_references and len(line) <= 64:
            m_txt_h = txt_heading_re.match(line)
            if m_txt_h and not line.endswith(".") and "(" not in line and "[" not in line:
                _flush_para()
                current_section = line
                continue

        if not line:
            _flush_para()
            continue

        if in_references and re.match(r"^(?:\[\d+\]|\d+[.)]\s+|-\s+|\*\s+)", line):
            _flush_para()
            para_buf.append(line)
            continue

        para_buf.append(line)

    _flush_para()
    return body_blocks, ref_lines


def _read_manuscript_sections(
    manuscript_path: Path,
) -> tuple[str, list[tuple[str, str]], list[str]]:
    suffix = manuscript_path.suffix.lower()
    fmt = suffix.lstrip(".")
    if fmt == "docx":
        blocks = _read_docx_blocks(manuscript_path)
        body_blocks: list[tuple[str, str]] = []
        ref_lines: list[str] = []
        current_section = "Preamble"
        in_references = False
        for text, is_heading, heading_text in blocks:
            if is_heading:
                if _is_ref_heading(heading_text):
                    in_references = True
                    current_section = heading_text
                else:
                    in_references = False
                    current_section = heading_text
                continue
            if in_references:
                ref_lines.append(text)
            else:
                body_blocks.append((current_section, text))
        return fmt, body_blocks, ref_lines

    text = manuscript_path.read_text(encoding="utf-8")
    body_blocks, ref_lines = _read_text_blocks(text, fmt)
    return fmt, body_blocks, ref_lines


def _split_sentences(paragraph: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", paragraph).strip()
    if not cleaned:
        return []
    # Protect common abbreviations from sentence splitting
    protected = cleaned
    abbrevs = ("et al.", "e.g.", "i.e.", "cf.", "vs.", "Fig.", "Figs.", "Eq.", "Eqs.", "No.", "Vol.", "Dr.", "Prof.", "St.", "pp.", "p.")
    placeholders: dict[str, str] = {}
    for idx, abbr in enumerate(abbrevs):
        token = f"__ABBR_{idx}__"
        if abbr in protected:
            protected = protected.replace(abbr, token)
            placeholders[token] = abbr
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\"'\\@])", protected)
    sentences: list[str] = []
    for part in parts:
        restored = part
        for token, abbr in placeholders.items():
            restored = restored.replace(token, abbr)
        restored = restored.strip()
        if restored:
            sentences.append(restored)
    return sentences


def _clean_latex_value(val: str) -> str:
    text = val.strip()
    text = re.sub(r"\\['\"`^~=.uvHcdbrt]\{?([A-Za-z])\}?", r"\1", text)
    text = text.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", text).strip()


def _parse_bibtex_authors(raw: str) -> list[str]:
    cleaned = _clean_latex_value(raw)
    if not cleaned:
        return []
    parts = re.split(r"\s+and\s+", cleaned, flags=re.IGNORECASE)
    return [p.strip() for p in parts if p.strip()]


def _extract_surname(author: str) -> str:
    text = author.strip()
    if not text:
        return ""
    if "," in text:
        last = text.split(",", 1)[0].strip()
    else:
        tokens = [t for t in text.split() if t]
        last = tokens[-1] if tokens else ""
    last = unicodedata.normalize("NFKD", last).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9'-]", "", last).lower()


def _parse_bib_file(bib_path: Path) -> list[dict[str, Any]]:
    text = bib_path.read_text(encoding="utf-8", errors="replace")
    entries: list[dict[str, Any]] = []
    idx = 0
    n = len(text)
    while idx < n:
        at_pos = text.find("@", idx)
        if at_pos < 0:
            break
        m_head = re.match(r"@([A-Za-z]+)\s*([{(])", text[at_pos:])
        if not m_head:
            idx = at_pos + 1
            continue
        entry_type = m_head.group(1).lower()
        open_ch = m_head.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        pos = at_pos + m_head.end()
        depth = 1
        in_quote = False
        escaped = False
        start_body = pos
        while pos < n and depth > 0:
            ch = text[pos]
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"' and depth == 1:
                in_quote = not in_quote
            elif not in_quote:
                if ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    depth -= 1
            pos += 1
        body = text[start_body : pos - 1]
        idx = pos
        if entry_type in ("string", "preamble", "comment"):
            continue
        comma_pos = body.find(",")
        if comma_pos < 0:
            continue
        cite_key = body[:comma_pos].strip()
        fields_str = body[comma_pos + 1 :]
        fields: dict[str, str] = {}
        f_idx = 0
        fn = len(fields_str)
        while f_idx < fn:
            while f_idx < fn and fields_str[f_idx] in " \t\r\n,":
                f_idx += 1
            if f_idx >= fn:
                break
            m_name = re.match(r"([A-Za-z0-9_:-]+)\s*=\s*", fields_str[f_idx:])
            if not m_name:
                break
            fname = m_name.group(1).lower()
            f_idx += m_name.end()
            if f_idx >= fn:
                break
            val_parts: list[str] = []
            while f_idx < fn:
                while f_idx < fn and fields_str[f_idx] in " \t\r\n":
                    f_idx += 1
                if f_idx >= fn:
                    break
                cur = fields_str[f_idx]
                if cur == "{":
                    f_idx += 1
                    bdepth = 1
                    vstart = f_idx
                    while f_idx < fn and bdepth > 0:
                        if fields_str[f_idx] == "\\" and f_idx + 1 < fn:
                            f_idx += 2
                            continue
                        if fields_str[f_idx] == "{":
                            bdepth += 1
                        elif fields_str[f_idx] == "}":
                            bdepth -= 1
                        f_idx += 1
                    val_parts.append(fields_str[vstart : f_idx - 1])
                elif cur == '"':
                    f_idx += 1
                    vstart = f_idx
                    bdepth = 0
                    while f_idx < fn:
                        if fields_str[f_idx] == "\\" and f_idx + 1 < fn:
                            f_idx += 2
                            continue
                        if fields_str[f_idx] == "{":
                            bdepth += 1
                        elif fields_str[f_idx] == "}" and bdepth > 0:
                            bdepth -= 1
                        elif fields_str[f_idx] == '"' and bdepth == 0:
                            break
                        f_idx += 1
                    val_parts.append(fields_str[vstart:f_idx])
                    if f_idx < fn and fields_str[f_idx] == '"':
                        f_idx += 1
                else:
                    m_bare = re.match(r"([^,\r\n#]+)", fields_str[f_idx:])
                    if m_bare:
                        val_parts.append(m_bare.group(1).strip())
                        f_idx += m_bare.end()
                    else:
                        break
                while f_idx < fn and fields_str[f_idx] in " \t\r\n":
                    f_idx += 1
                if f_idx < fn and fields_str[f_idx] == "#":
                    f_idx += 1
                    continue
                break
            fields[fname] = " ".join(p for p in val_parts if p).strip()

        title = _clean_latex_value(fields.get("title", ""))
        authors = _parse_bibtex_authors(fields.get("author", "") or fields.get("editor", ""))
        year_raw = _clean_latex_value(fields.get("year", "") or fields.get("date", ""))
        m_yr = re.search(r"((?:19|20)\d{2}[a-z]?)", year_raw)
        year = m_yr.group(1) if m_yr else year_raw
        venue = _clean_latex_value(
            fields.get("journal", "")
            or fields.get("journaltitle", "")
            or fields.get("booktitle", "")
            or fields.get("publisher", "")
        )
        doi = normalize_doi(_clean_latex_value(fields.get("doi", "")))
        eprint = _clean_latex_value(fields.get("eprint", ""))
        url = _clean_latex_value(fields.get("url", ""))
        arxiv_id = ""
        if "arxiv" in fields.get("archiveprefix", "").lower() or "arxiv" in venue.lower() or "arxiv" in url.lower():
            arxiv_id = extract_arxiv_id(eprint or url or doi)
        elif eprint and re.match(r"^\d{4}\.\d{4,5}(?:v\d+)?$", eprint):
            arxiv_id = eprint
        elif doi and "10.48550/arxiv" in doi:
            arxiv_id = extract_arxiv_id(doi)

        first_surname = _extract_surname(authors[0]) if authors else ""
        entries.append({
            "ref_id": cite_key or f"bib-{len(entries) + 1}",
            "cite_key": cite_key,
            "ref_number": None,
            "source_kind": "bib",
            "entry_type": entry_type,
            "title": title,
            "authors": authors,
            "first_author_surname": first_surname,
            "year": year,
            "venue": venue,
            "doi": doi,
            "arxiv_id": arxiv_id,
            "url": url,
            "raw_entry": body.strip(),
        })
    return entries


def _parse_in_doc_references(ref_lines: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for line in ref_lines:
        raw = line.strip()
        if not raw:
            continue
        ref_number: int | None = None
        cite_key = ""
        text = raw

        m_tex = re.match(r"^\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}\s*(.*)$", text)
        if m_tex:
            cite_key = m_tex.group(1).strip()
            text = m_tex.group(2).strip()
        else:
            m_num = re.match(r"^(?:\[(\d+)\]|(\d+)[.)])\s+(.*)$", text)
            if m_num:
                num_str = m_num.group(1) or m_num.group(2)
                ref_number = int(num_str)
                text = m_num.group(3).strip()
            else:
                text = re.sub(r"^[-*]\s+", "", text).strip()

        doi = ""
        m_doi = re.search(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/[^\s\]>),;\"']+)", text, re.IGNORECASE)
        if m_doi:
            doi = normalize_doi(m_doi.group(1).rstrip(".,;)"))

        arxiv_id = ""
        m_arxiv = re.search(r"(?:arXiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)(\d{4}\.\d{4,5}(?:v\d+)?)", text, re.IGNORECASE)
        if m_arxiv:
            arxiv_id = m_arxiv.group(1)
        elif doi and "10.48550/arxiv" in doi:
            arxiv_id = extract_arxiv_id(doi)

        url = ""
        m_url = re.search(r"(https?://[^\s<>)\]]+)", text)
        if m_url:
            url = m_url.group(1).rstrip(".,;)")

        year = ""
        m_paren_yr = re.search(r"\(((?:19|20)\d{2}[a-z]?)\)", text)
        if m_paren_yr:
            year = m_paren_yr.group(1)
        else:
            m_yr = re.search(r"\b((?:19|20)\d{2}[a-z]?)\b", text)
            if m_yr:
                year = m_yr.group(1)

        authors: list[str] = []
        title = ""
        venue = ""
        if m_paren_yr:
            author_part = text[: m_paren_yr.start()].strip().rstrip(".,;")
            rest = text[m_paren_yr.end() :].strip().lstrip(".,: ")
            if author_part:
                authors = [
                    a.strip()
                    for a in re.split(r"\s*(?:;|&|\band\b)\s*", author_part)
                    if a.strip()
                ]
            m_q = re.match(r'^["“](.+?)["”][.,]?\s*(.*)$', rest)
            if m_q:
                title = m_q.group(1).strip()
                venue = m_q.group(2).strip()
            else:
                parts = [p.strip() for p in re.split(r"\.\s+", rest, maxsplit=1) if p.strip()]
                if parts:
                    title = parts[0].rstrip(".")
                if len(parts) > 1:
                    venue = parts[1]
        else:
            m_q = re.search(r'["“](.+?)["”]', text)
            if m_q:
                title = m_q.group(1).strip().rstrip(",.")
                author_part = text[: m_q.start()].strip().rstrip(",.")
                if author_part:
                    authors = [
                        a.strip()
                        for a in re.split(r"\s*(?:,|;|&|\band\b)\s*", author_part)
                        if a.strip() and len(a.strip()) > 1
                    ]
                venue = text[m_q.end() :].strip().lstrip(",. ")
            else:
                segs = [s.strip() for s in re.split(r"\.\s+", text) if s.strip()]
                if segs:
                    authors = [segs[0]]
                if len(segs) >= 2:
                    title = segs[1].rstrip(".")
                if len(segs) >= 3:
                    venue = segs[2]

        first_surname = _extract_surname(authors[0]) if authors else ""
        if not first_surname and text:
            m_first = re.match(r"^([^\W\d_][^\W\d_'.-]+)", text)
            if m_first:
                first_surname = _extract_surname(m_first.group(1))

        ref_id = cite_key or (f"ref-{ref_number}" if ref_number is not None else f"ref-{len(entries) + 1}")
        entries.append({
            "ref_id": ref_id,
            "cite_key": cite_key,
            "ref_number": ref_number,
            "source_kind": "in_doc",
            "entry_type": "article",
            "title": title,
            "authors": authors,
            "first_author_surname": first_surname,
            "year": year,
            "venue": venue,
            "doi": doi,
            "arxiv_id": arxiv_id,
            "url": url,
            "raw_entry": raw,
        })
    return entries


def _merge_reference_lists(
    bib_refs: list[dict[str, Any]],
    indoc_refs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = [dict(r) for r in bib_refs]
    for r in indoc_refs:
        matched_idx: int | None = None
        for idx, existing in enumerate(merged):
            if _identifier_match(r, existing) is False:
                continue
            if r["cite_key"] and existing["cite_key"] and r["cite_key"] == existing["cite_key"]:
                matched_idx = idx
                break
            if r["doi"] and existing["doi"] and r["doi"] == existing["doi"]:
                matched_idx = idx
                break
            if r["arxiv_id"] and existing["arxiv_id"] and r["arxiv_id"] == existing["arxiv_id"]:
                matched_idx = idx
                break
            if (
                existing["source_kind"] == "bib"
                and r["title"]
                and existing["title"]
                and (not r["year"] or not existing["year"] or r["year"] == existing["year"])
                and fuzz.token_set_ratio(normalize_title_unicode(r["title"]), normalize_title_unicode(existing["title"])) >= 88
            ):
                matched_idx = idx
                break
        if matched_idx is not None:
            ex = merged[matched_idx]
            ex["source_kind"] = "bib+in_doc"
            if r["ref_number"] is not None and ex["ref_number"] is None:
                ex["ref_number"] = r["ref_number"]
            for field_name in ("doi", "arxiv_id", "url", "title", "year", "venue"):
                if not ex.get(field_name) and r.get(field_name):
                    ex[field_name] = r[field_name]
            if not ex["authors"] and r["authors"]:
                ex["authors"] = r["authors"]
                ex["first_author_surname"] = r["first_author_surname"]
        else:
            merged.append(dict(r))
    return merged


def _discover_bib_files(manuscript_path: Path, explicit_bib: Path | str | None) -> list[Path]:
    if explicit_bib is not None and str(explicit_bib).strip():
        bib_p = Path(explicit_bib).expanduser()
        if _has_any_linked_ancestor(bib_p) or _is_linked_node(bib_p):
            raise ValidationError(f"Bib file must not be or traverse a symlink/junction: {bib_p}")
        if not bib_p.exists() or not bib_p.is_file():
            raise FileNotFoundError(f"Bib file not found: {bib_p}")
        return [bib_p.resolve()]

    parent = manuscript_path.parent
    discovered: list[Path] = []
    if manuscript_path.suffix.lower() == ".tex":
        try:
            tex_text = _strip_tex_comments(manuscript_path.read_text(encoding="utf-8"))
        except OSError:
            tex_text = ""
        for m in re.finditer(r"\\(?:bibliography|addbibresource)\{([^}]+)\}", tex_text):
            for name in m.group(1).split(","):
                clean_name = name.strip()
                if not clean_name:
                    continue
                if not clean_name.endswith(".bib"):
                    clean_name += ".bib"
                cand = parent / clean_name
                if cand.is_file() and not _is_linked_node(cand) and cand.resolve() not in discovered:
                    discovered.append(cand.resolve())
    if not discovered and parent.is_dir():
        for cand in sorted(parent.glob("*.bib")):
            if cand.is_file() and not _is_linked_node(cand):
                discovered.append(cand.resolve())
    return discovered


def _parse_author_year_clause(clause: str) -> dict[str, Any] | None:
    text = clause.strip()
    if not text:
        return None
    text = re.sub(
        r"^(?:e\.g\.|i\.e\.|see\s+also|see|cf\.|compare|for\s+example|e\.g|i\.e)\s*,?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    m_yr = re.search(r"\b((?:19|20)\d{2}[a-z]?)\b", text)
    if not m_yr:
        return None
    year = m_yr.group(1)
    before = text[: m_yr.start()].strip().rstrip(",").strip()
    after = text[m_yr.end() :].strip().lstrip(", ").strip()
    if not before:
        return None
    # Reject numeric-only or non-author clauses
    words = re.findall(r"[^\W\d_][^\W\d_'.-]*", before)
    if not words:
        return None
    lower_words = [w.lower().strip(".") for w in words]
    if all(w in _NON_AUTHOR_TOKENS for w in lower_words):
        return None
    if lower_words[0] in {"fig", "figure", "table", "tab", "eq", "equation", "section", "sec", "chapter"}:
        return None
    # Must contain at least one capitalized token (author or org)
    if not any(w[0].isupper() for w in words if w.lower() not in _PARTICLES):
        return None

    # Extract first author surname (strip "et al." and secondary authors)
    first_chunk = re.split(r"\s*(?:&|\band\b|,)\s*", before, maxsplit=1)[0].strip()
    first_chunk = re.sub(r"\bet\s+al\.?", "", first_chunk, flags=re.IGNORECASE).strip()
    tokens = [t for t in first_chunk.split() if t]
    if not tokens:
        return None
    # Handle "Smith J." vs "van der Waals" vs "Smith"
    if len(tokens) >= 2 and len(tokens[-1].rstrip(".")) == 1:
        surname_raw = tokens[-2]
    else:
        surname_raw = tokens[-1]
    surname = _extract_surname(surname_raw)
    if not surname or surname in _NON_AUTHOR_TOKENS:
        return None

    authors_hint = [surname]
    if "&" in before or re.search(r"\band\b", before, re.IGNORECASE):
        second_part = re.split(r"\s*(?:&|\band\b)\s*", before, maxsplit=1)[-1].strip()
        second_surname = _extract_surname(second_part.split(",")[0])
        if second_surname and second_surname not in _NON_AUTHOR_TOKENS:
            authors_hint.append(second_surname)

    return {
        "surname": surname,
        "authors_hint": authors_hint,
        "year": year,
        "locator": after,
    }


def _expand_numeric_list(spec: str) -> list[int]:
    nums: list[int] = []
    for part in spec.split(","):
        item = part.strip()
        if not item:
            continue
        m_range = re.match(r"^(\d+)\s*[-–—]\s*(\d+)$", item)
        if m_range:
            lo, hi = int(m_range.group(1)), int(m_range.group(2))
            if 1 <= lo <= hi <= 999 and (hi - lo) <= 50:
                nums.extend(range(lo, hi + 1))
            continue
        if item.isdigit():
            val = int(item)
            if 1 <= val <= 999:
                nums.append(val)
    return nums


def _extract_sentence_citations(sentence: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    covered_spans: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in covered_spans)

    # 1. LaTeX citations
    latex_re = re.compile(
        r"\\(?:cite|citep|citet|parencite|textcite|citeauthor|citeyear|autocite|footcite|fullcite)\*?(?:\[[^\]]*\]){0,2}\{([^}]+)\}"
    )
    for m in latex_re.finditer(sentence):
        covered_spans.append((m.start(), m.end()))
        for key in m.group(1).split(","):
            ckey = key.strip()
            if ckey:
                found.append({
                    "raw_citation": m.group(0),
                    "citation_style": "latex",
                    "cite_key": ckey,
                    "ref_number": None,
                    "authors_hint": [],
                    "year_hint": "",
                    "locator": "",
                })

    # 2. Pandoc bracketed [@key; @key2, p. 4]
    pandoc_bracket_re = re.compile(r"\[([^\[\]]*@[A-Za-z][A-Za-z0-9_:.#$%&\-+?<>~/]*[^\[\]]*)\]")
    for m in pandoc_bracket_re.finditer(sentence):
        if _overlaps(m.start(), m.end()):
            continue
        covered_spans.append((m.start(), m.end()))
        for km in re.finditer(r"@([A-Za-z][A-Za-z0-9_:.#$%&\-+?<>~/]*)", m.group(1)):
            found.append({
                "raw_citation": m.group(0),
                "citation_style": "pandoc",
                "cite_key": km.group(1).rstrip(".,;"),
                "ref_number": None,
                "authors_hint": [],
                "year_hint": "",
                "locator": "",
            })

    # 3. Pandoc narrative @smith2023
    pandoc_narr_re = re.compile(r"(?<![A-Za-z0-9._%+-])@([A-Za-z][A-Za-z0-9_:-]*\d{4}[a-z]?)")
    for m in pandoc_narr_re.finditer(sentence):
        if _overlaps(m.start(), m.end()):
            continue
        covered_spans.append((m.start(), m.end()))
        found.append({
            "raw_citation": m.group(0),
            "citation_style": "pandoc",
            "cite_key": m.group(1),
            "ref_number": None,
            "authors_hint": [],
            "year_hint": "",
            "locator": "",
        })

    # 4. Numeric brackets [1], [2, 4-6] (not followed by '(' markdown link or ':' footnote def)
    numeric_re = re.compile(r"\[(\s*\d+(?:\s*[-–—]\s*\d+)?(?:\s*,\s*\d+(?:\s*[-–—]\s*\d+)?)*\s*)\](?![(:])")
    for m in numeric_re.finditer(sentence):
        if _overlaps(m.start(), m.end()):
            continue
        prefix = sentence[max(0, m.start() - 12) : m.start()].lower()
        if re.search(r"(?:table|fig\.?|figure|eq\.?|section)\s*$", prefix):
            continue
        nums = _expand_numeric_list(m.group(1))
        if not nums:
            continue
        covered_spans.append((m.start(), m.end()))
        for num in nums:
            found.append({
                "raw_citation": m.group(0),
                "citation_style": "numeric",
                "cite_key": "",
                "ref_number": num,
                "authors_hint": [],
                "year_hint": "",
                "locator": "",
            })

    # 5. Author-year narrative: Smith et al. (2023), Öztürk (2023), Chen & Lin (2024), van der Berg (2021)
    # Note: match BEFORE parenthetical so "(2023)" isn't re-inspected.
    narr_re = re.compile(
        rf"\b((?:{_UC_CHAR_CLASS}{_NAME_BODY_CLASS}|"
        rf"(?:van|von|de|del|di|da|du|la|le)\s+(?:der\s+|den\s+)?{_UC_CHAR_CLASS}{_NAME_BODY_CLASS})"
        rf"(?:\s+(?:et\s+al\.?|(?:\&|and)\s+(?:(?:van|von|de|del|di|da|du|la|le)\s+(?:der\s+|den\s+)?)?{_UC_CHAR_CLASS}{_NAME_BODY_CLASS}))?)"
        r"\s*\(((?:19|20)\d{2}[a-z]?)(?:,\s*([^)]+))?\)"
    )
    for m in narr_re.finditer(sentence):
        if _overlaps(m.start(), m.end()):
            continue
        author_expr = m.group(1).strip()
        first_word = author_expr.split()[0].lower().strip(".")
        if first_word in _NON_AUTHOR_TOKENS:
            continue
        parsed = _parse_author_year_clause(f"{author_expr}, {m.group(2)}")
        if not parsed:
            continue
        covered_spans.append((m.start(), m.end()))
        found.append({
            "raw_citation": m.group(0),
            "citation_style": "author_year_narrative",
            "cite_key": "",
            "ref_number": None,
            "authors_hint": parsed["authors_hint"],
            "year_hint": parsed["year"],
            "locator": (m.group(3) or "").strip(),
        })

    # 6. Author-year parenthetical: (Smith, 2023; Chen & Lin, 2024, p. 7)
    paren_re = re.compile(r"\(([^()]*?(?:19|20)\d{2}[a-z]?[^()]*)\)")
    for m in paren_re.finditer(sentence):
        if _overlaps(m.start(), m.end()):
            continue
        inner = m.group(1)
        clauses = [c.strip() for c in inner.split(";") if c.strip()]
        parsed_clauses = []
        for clause in clauses:
            p = _parse_author_year_clause(clause)
            if p is not None:
                parsed_clauses.append(p)
        if not parsed_clauses:
            continue
        covered_spans.append((m.start(), m.end()))
        for p in parsed_clauses:
            found.append({
                "raw_citation": m.group(0),
                "citation_style": "author_year_parenthetical",
                "cite_key": "",
                "ref_number": None,
                "authors_hint": p["authors_hint"],
                "year_hint": p["year"],
                "locator": p["locator"],
            })

    return found


def _match_occurrence_to_ref(
    occ: dict[str, Any],
    references: list[dict[str, Any]],
    warnings: list[str],
    occ_id: str,
) -> dict[str, Any] | None:
    def unique(matches: list[dict[str, Any]]) -> dict[str, Any] | None:
        if len(matches) > 1:
            warnings.append(f"Ambiguous reference for {occ_id}. Check the citation key or year suffix.")
        return matches[0] if len(matches) == 1 else None

    ckey = occ.get("cite_key", "")
    if ckey:
        exact = [ref for ref in references if ref.get("cite_key") == ckey]
        return unique(exact or [
            ref for ref in references if (ref.get("cite_key") or "").lower() == ckey.lower()
        ])

    rnum = occ.get("ref_number")
    if rnum is not None:
        return unique([ref for ref in references if ref.get("ref_number") == rnum])

    authors_hint = occ.get("authors_hint") or []
    year_hint = (occ.get("year_hint") or "").strip().lower()
    if authors_hint and year_hint:
        primary_surname = authors_hint[0].lower()
        year_4 = year_hint[:4]
        candidates: list[dict[str, Any]] = []
        for ref in references:
            ref_year = str(ref.get("year") or "").strip().lower()
            if not ref_year:
                continue
            if ref_year != year_hint and (len(year_hint) > 4 or ref_year[:4] != year_4):
                continue
            ref_surnames = [_extract_surname(a) for a in (ref.get("authors") or [])]
            if ref.get("first_author_surname"):
                if ref["first_author_surname"].lower() == primary_surname:
                    candidates.append(ref)
                    continue
            if primary_surname in ref_surnames:
                candidates.append(ref)
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            # Prefer exact year suffix match (e.g. 2023a) and secondary author match
            exact_yr = [c for c in candidates if str(c.get("year") or "").strip().lower() == year_hint]
            pool = exact_yr or candidates
            if len(authors_hint) > 1:
                sec = authors_hint[1].lower()
                sec_hits = [
                    c for c in pool
                    if any(_extract_surname(a) == sec for a in (c.get("authors") or []))
                ]
                if sec_hits:
                    return unique(sec_hits)
            return unique(pool)
    return None


# ---------------------------------------------------------------------------
# 6-Category Role Classification & cited_aspect
# ---------------------------------------------------------------------------

_ROLE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "limitation_counterevidence",
        (
            "however", "limitation", "limitations", "fail", "failed", "fails",
            "cannot", "unable", "drawback", "shortcoming", "contradict", "contradicts",
            "inconsistent", "contrary", "overestimate", "underestimate", "bias",
            "biases", "caveat", "unlike", "critique", "lacks", "neglect", "neglected",
            "ignored", "limited to", "fails to", "unreliable", "challenged",
        ),
    ),
    (
        "empirical_comparison",
        (
            "consistent with", "in line with", "agree with", "agrees with",
            "corroborate", "outperform", "outperforms", "exceed", "higher than",
            "lower than", "compared with", "compared to", "versus", "vs.",
            "similar to", "differ from", "differs from", "prior findings",
            "previous studies", "reported that", "showed that", "observed that",
            "found that", "demonstrated that",
        ),
    ),
    (
        "data_benchmark",
        (
            "dataset", "datasets", "data set", "benchmark", "benchmarks", "corpus",
            "inventory", "survey data", "reanalysis", "training set", "test set",
            "ground truth", "obtained from", "downloaded from", "era5", "fema",
            "usgs", "census", "gauge", "satellite imagery", "observations from",
        ),
    ),
    (
        "methodology_model",
        (
            "following", "using the", "adopted", "implemented", "based on",
            "method", "methods", "methodology", "model", "algorithm", "pipeline",
            "architecture", "estimator", "regression", "equation", "formulation",
            "protocol", "simulated with", "calibrated", "hyperparameter", "metric",
            "loss function", "software", "package", "procedure", "we use", "we apply",
        ),
    ),
    (
        "theory_mechanism",
        (
            "theory", "theoretical", "hypothesis", "hypothesized", "mechanism",
            "mechanisms", "protection motivation", "bounded rationality",
            "principle", "conceptual", "postulates", "predicts that",
            "explains why", "causal pathway", "cognitive", "behavioral",
            "paradigm", "framework",
        ),
    ),
)


def classify_citation_role(sentence: str, section: str = "") -> tuple[str, str]:
    """Classify a citation occurrence into one of 6 roles and generate a concise cited_aspect."""
    sent_low = sentence.lower()
    sec_low = section.lower()

    scores: dict[str, int] = {cat: 0 for cat in CITATION_CATEGORIES}
    for cat, cues in _ROLE_RULES:
        for cue in cues:
            if cue in sent_low:
                scores[cat] += 2

    if any(k in sec_low for k in ("limit", "future work", "threats to validity")):
        scores["limitation_counterevidence"] += 2
    if any(k in sec_low for k in ("result", "finding", "discussion", "evaluation", "experiment")):
        scores["empirical_comparison"] += 1
    if any(k in sec_low for k in ("data", "material", "study area", "benchmark")):
        scores["data_benchmark"] += 2
    if any(k in sec_low for k in ("method", "approach", "model", "setup", "implementation")):
        scores["methodology_model"] += 2
    if any(k in sec_low for k in ("theory", "theoretical", "conceptual", "framework")):
        scores["theory_mechanism"] += 2
    if any(k in sec_low for k in ("intro", "background", "related work", "literature")):
        scores["background_framing"] += 1

    best_cat = "background_framing"
    best_score = 0
    for cat in (
        "limitation_counterevidence",
        "data_benchmark",
        "methodology_model",
        "empirical_comparison",
        "theory_mechanism",
        "background_framing",
    ):
        if scores[cat] > best_score:
            best_score = scores[cat]
            best_cat = cat

    # Derive concise cited_aspect from sentence without inventing outside details
    clean_sent = re.sub(r"\([^()]*\)", "", sentence)
    clean_sent = re.sub(r"\[[^\[\]]*\]", "", clean_sent)
    clean_sent = re.sub(r"\\(?:cite|citep|citet|parencite|textcite)\*?\{[^}]+\}", "", clean_sent)
    clean_sent = re.sub(r"\s+", " ", clean_sent).strip(" ,.;:")
    if len(clean_sent) > 96:
        clean_sent = clean_sent[:93].rsplit(" ", 1)[0].rstrip(" ,.;:") + "..."
    aspect = f"{best_cat}: {clean_sent}" if clean_sent else best_cat
    return best_cat, aspect


def extract_manuscript_citations(
    manuscript_path: Path | str,
    *,
    bib_path: Path | str | None = None,
    discover_bib: bool = True,
) -> dict[str, Any]:
    """Extract citation occurrences, bibliography entries, and bidirectional checks."""
    raw_ms = Path(manuscript_path).expanduser()
    if _has_any_linked_ancestor(raw_ms) or _is_linked_node(raw_ms):
        return {
            "ok": False,
            "error": f"Manuscript path must not be or traverse a symlink/junction: {raw_ms}",
        }
    if not raw_ms.exists() or not raw_ms.is_file():
        return {"ok": False, "error": f"Manuscript file not found: {raw_ms}"}

    ms_resolved = raw_ms.resolve()
    suffix = ms_resolved.suffix.lower()
    if suffix not in MANUSCRIPT_EXTENSIONS:
        return {
            "ok": False,
            "error": f"Unsupported manuscript extension {suffix!r}; expected one of {MANUSCRIPT_EXTENSIONS}",
        }

    try:
        fmt, body_blocks, ref_lines = _read_manuscript_sections(ms_resolved)
    except Exception as exc:
        return {"ok": False, "error": f"Failed to parse manuscript {ms_resolved}: {exc}"}

    try:
        explicit_bib = bib_path is not None and str(bib_path).strip()
        bib_files = _discover_bib_files(ms_resolved, bib_path) if discover_bib or explicit_bib else []
        bib_refs: list[dict[str, Any]] = []
        for bf in bib_files:
            bib_refs.extend(_parse_bib_file(bf))
    except Exception as exc:
        return {"ok": False, "error_input": "bib", "error": f"Failed to read bibliography: {exc}"}

    indoc_refs = _parse_in_doc_references(ref_lines)
    references = _merge_reference_lists(bib_refs, indoc_refs)
    for ref in references:
        ref["occurrence_ids"] = []

    occurrences: list[dict[str, Any]] = []
    cited_not_in_references: list[dict[str, Any]] = []
    sections_seen: list[str] = []
    warnings: list[str] = []

    for section, block_text in body_blocks:
        if section not in sections_seen:
            sections_seen.append(section)
        for sentence in _split_sentences(block_text):
            tokens = _extract_sentence_citations(sentence)
            for tok in tokens:
                occ_id = f"occ-{len(occurrences) + 1}"
                category, cited_aspect = classify_citation_role(sentence, section)
                matched_ref = _match_occurrence_to_ref(tok, references, warnings, occ_id)
                occ = {
                    "occurrence_id": occ_id,
                    "manuscript_section": section,
                    "sentence": sentence,
                    "raw_citation": tok["raw_citation"],
                    "citation_style": tok["citation_style"],
                    "cite_key": tok["cite_key"],
                    "ref_id": matched_ref["ref_id"] if matched_ref else None,
                    "ref_number": tok["ref_number"],
                    "authors_hint": tok["authors_hint"],
                    "year_hint": tok["year_hint"],
                    "locator": tok["locator"],
                    "category": category,
                    "cited_aspect": cited_aspect,
                }
                occurrences.append(occ)
                if matched_ref is not None:
                    matched_ref["occurrence_ids"].append(occ_id)
                else:
                    cited_not_in_references.append({
                        "occurrence_id": occ_id,
                        "manuscript_section": section,
                        "raw_citation": tok["raw_citation"],
                        "cite_key": tok["cite_key"],
                        "ref_number": tok["ref_number"],
                        "authors_hint": tok["authors_hint"],
                        "year_hint": tok["year_hint"],
                        "sentence": sentence,
                    })

    uncited_references = [
        {
            "ref_id": ref["ref_id"],
            "cite_key": ref["cite_key"],
            "ref_number": ref["ref_number"],
            "title": ref["title"],
            "year": ref["year"],
            "doi": ref["doi"],
        }
        for ref in references
        if not ref["occurrence_ids"]
    ]

    return {
        "ok": True,
        "manuscript_path": str(ms_resolved),
        "manuscript_slug": _slugify_stem(ms_resolved.stem),
        "format": fmt,
        "sections": sections_seen,
        "occurrences": occurrences,
        "references": references,
        "cited_not_in_references": cited_not_in_references,
        "uncited_references": uncited_references,
        "bib_paths": [str(p) for p in bib_files],
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Zotero / Obsidian / Local Corpus Helpers
# ---------------------------------------------------------------------------

class _ZoteroAdapter:
    """Unified adapter over ZoteroDualClient and raw pyzotero/mock clients."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.is_dual = hasattr(client, "_read") and hasattr(client, "web")

    def list_collections(self) -> list[dict[str, Any]]:
        if hasattr(self.client, "get_collections"):
            return list(self.client.get_collections() or [])
        colls: list[dict[str, Any]] = []
        start = 0
        while True:
            chunk = self.client.collections(limit=100, start=start) or []
            if not chunk:
                break
            colls.extend(chunk)
            if len(chunk) < 100:
                break
            start += 100
        return colls

    def create_collection(self, name: str, parent_key: str | bool = False) -> str:
        if hasattr(self.client, "create_collection"):
            res = self.client.create_collection(name, parent_key=parent_key)
        else:
            res = self.client.create_collections([{"name": name, "parentCollection": parent_key}])
        return _extract_created_key(res)

    def list_all_items(self) -> list[dict[str, Any]]:
        if self.is_dual:
            items: list[dict[str, Any]] = []
            start = 0
            while True:
                chunk = self.client._read("items", limit=100, start=start) or []
                if not chunk:
                    break
                items.extend(chunk)
                if len(chunk) < 100:
                    break
                start += 100
            return items
        if hasattr(self.client, "items"):
            try:
                return list(self.client.items(limit=500) or [])
            except TypeError:
                return list(self.client.items() or [])
        return []

    def search(self, query: str) -> list[dict[str, Any]]:
        if hasattr(self.client, "search"):
            return list(self.client.search(query) or [])
        if hasattr(self.client, "items"):
            return list(self.client.items(q=query, limit=25) or [])
        return []

    def get_children(self, item_key: str) -> list[dict[str, Any]]:
        if hasattr(self.client, "get_children"):
            return list(self.client.get_children(item_key) or [])
        if hasattr(self.client, "children"):
            return list(self.client.children(item_key) or [])
        return []

    def search_by_tag(self, tag: str) -> list[dict[str, Any]]:
        if self.is_dual:
            items: list[dict[str, Any]] = []
            start = 0
            while True:
                chunk = self.client._read("items", tag=tag, limit=100, start=start) or []
                if not chunk:
                    break
                items.extend(chunk)
                if len(chunk) < 100:
                    break
                start += 100
            return items
        if hasattr(self.client, "search_by_tag"):
            try:
                return list(self.client.search_by_tag(tag, limit=500) or [])
            except TypeError:
                return list(self.client.search_by_tag(tag) or [])
        if hasattr(self.client, "items"):
            try:
                items = []
                start = 0
                while True:
                    chunk = self.client.items(tag=tag, limit=100, start=start) or []
                    if not chunk:
                        break
                    items.extend(chunk)
                    if len(chunk) < 100:
                        break
                    start += 100
                return items
            except TypeError:
                return list(self.client.items(tag=tag, limit=500) or [])
        return []

    def get_template(self, item_type: str = "journalArticle") -> dict[str, Any]:
        if hasattr(self.client, "get_template"):
            return dict(self.client.get_template(item_type))
        if hasattr(self.client, "item_template"):
            return dict(self.client.item_template(item_type))
        return {"itemType": item_type, "title": "", "creators": [], "tags": [], "collections": []}

    def create_item(self, item_data: dict[str, Any]) -> str:
        if hasattr(self.client, "create_item"):
            res = self.client.create_item(item_data)
        else:
            res = self.client.create_items([item_data])
        return _extract_created_key(res)

    def create_note(self, parent_key: str, html_content: str, tags: list[str]) -> str:
        if hasattr(self.client, "create_note"):
            res = self.client.create_note(parent_key, "Citation Audit", html_content, tags=tags)
        else:
            note = {
                "itemType": "note",
                "parentItem": parent_key,
                "note": html_content,
                "tags": [{"tag": t} for t in tags],
            }
            res = self.client.create_items([note])
        return _extract_created_key(res)

    def update_note(self, note_entry: dict[str, Any], html_content: str, tags: list[str]) -> None:
        data = dict(note_entry.get("data", note_entry))
        note_key = data.get("key") or note_entry.get("key") or ""
        existing_tags = [t.get("tag") for t in data.get("tags", []) if isinstance(t, dict) and t.get("tag")]
        for t in tags:
            if t not in existing_tags:
                existing_tags.append(t)
        updated_tags = [{"tag": t} for t in existing_tags]
        if hasattr(self.client, "update_item") and self.is_dual:
            self.client.update_item(note_key, {"note": html_content, "tags": updated_tags})
            return
        data["note"] = html_content
        data["tags"] = updated_tags
        web = getattr(self.client, "web", None) or self.client
        web.update_item(data)

    def add_tags(self, item_key: str, new_tags: list[str]) -> None:
        if hasattr(self.client, "add_tags"):
            self.client.add_tags(item_key, new_tags)
            return
        item = self.client.item(item_key)
        data = dict(item.get("data", item))
        existing = [t.get("tag") for t in data.get("tags", []) if isinstance(t, dict)]
        for t in new_tags:
            if t not in existing:
                data.setdefault("tags", []).append({"tag": t})
        self.client.update_item(data)

    def remove_tags(self, item_key: str, tags_to_remove: list[str]) -> None:
        if hasattr(self.client, "remove_tags"):
            self.client.remove_tags(item_key, tags_to_remove)
            return
        item = self.client.item(item_key)
        data = dict(item.get("data", item))
        rm_set = set(tags_to_remove)
        data["tags"] = [t for t in data.get("tags", []) if t.get("tag") not in rm_set]
        self.client.update_item(data)

    def move_to_collection(self, item_key: str, collection_key: str) -> None:
        if hasattr(self.client, "move_to_collection"):
            self.client.move_to_collection(item_key, collection_key)
            return
        item = self.client.item(item_key)
        data = dict(item.get("data", item))
        colls = list(data.get("collections") or [])
        if collection_key not in colls:
            colls.append(collection_key)
        data["collections"] = colls
        self.client.update_item(data)

    def delete_item(self, key: str) -> None:
        if hasattr(self.client, "delete_item") and self.is_dual:
            res = self.client.delete_item(key)
            if isinstance(res, dict) and not res.get("ok", True):
                raise RuntimeError(res.get("error") or f"Failed to delete {key}")
            return
        item = self.client.item(key)
        self.client.delete_item(item)

    def raw_pyzotero(self) -> Any:
        return getattr(self.client, "web", None) or self.client


def _extract_created_key(res: Any) -> str:
    if isinstance(res, str):
        return res
    if isinstance(res, dict):
        if res.get("key"):
            return str(res["key"])
        successful = res.get("successful")
        if isinstance(successful, dict) and successful:
            first = next(iter(successful.values()))
            if isinstance(first, dict):
                return str(first.get("key") or first.get("data", {}).get("key") or "")
        if isinstance(successful, list) and successful:
            first = successful[0]
            if isinstance(first, dict):
                return str(first.get("key") or first.get("data", {}).get("key") or "")
    return ""


def _parse_frontmatter_dict(text: str) -> tuple[dict[str, Any], str]:
    match = re.match(r"^(---\r?\n)(.*?)(\r?\n---\r?\n?)(.*)$", text, re.DOTALL)
    if not match:
        return {}, text
    try:
        parsed = yaml.safe_load(match.group(2)) or {}
    except Exception:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    return parsed, match.group(4)


def _update_frontmatter_fields(text: str, updates: dict[str, Any]) -> str:
    match = re.match(r"^(---\r?\n)(.*?)(\r?\n---\r?\n?)(.*)$", text, re.DOTALL)
    if not match:
        fm_str = yaml.safe_dump(updates, default_flow_style=False, allow_unicode=True, sort_keys=False).rstrip()
        return f"---\n{fm_str}\n---\n{text}"
    fm, body = _parse_frontmatter_dict(text)
    fm.update(updates)
    fm_str = yaml.safe_dump(fm, default_flow_style=False, allow_unicode=True, sort_keys=False).rstrip()
    return f"{match.group(1)}{fm_str}{match.group(3)}{body}"


def _extract_year_str(val: Any) -> str:
    if val is None:
        return ""
    m = re.search(r"((?:19|20)\d{2})", str(val))
    return m.group(1) if m else ""


def _identifier_match(ref: dict[str, Any], rec: dict[str, Any]) -> bool | None:
    """A conflicting identifier outweighs any title, file name or library key."""
    ref_doi = normalize_doi(str(ref.get("doi") or ""))
    rec_doi = normalize_doi(str(rec.get("doi") or ""))
    if ref_doi and rec_doi and ref_doi != rec_doi:
        return False

    def arxiv(record: dict[str, Any]) -> str:
        url = str(record.get("url") or "")
        return extract_arxiv_id(str(record.get("arxiv_id") or (url if "arxiv.org/" in url else "")))

    ref_arxiv, rec_arxiv = arxiv(ref), arxiv(rec)
    if ref_arxiv and rec_arxiv:
        return ref_arxiv == rec_arxiv
    if ref_doi and rec_doi:
        return True
    return None


def _ref_matches_record(ref: dict[str, Any], rec: dict[str, Any]) -> bool:
    match = _identifier_match(ref, rec)
    if match is not None:
        return match

    ref_title = normalize_title_unicode(str(ref.get("title") or ""))
    rec_title = normalize_title_unicode(str(rec.get("title") or ""))
    if ref_title and rec_title:
        ref_year = _extract_year_str(ref.get("year"))
        rec_year = _extract_year_str(rec.get("year"))
        if ref_year and rec_year and ref_year != rec_year:
            return False
        score = float(fuzz.token_set_ratio(ref_title, rec_title))
        if score >= 88.0:
            return True
    return False


def _index_zotero_library(adapter: _ZoteroAdapter) -> list[dict[str, Any]]:
    raw_items = adapter.list_all_items()
    pdfs_by_parent: dict[str, str] = {}
    records: list[dict[str, Any]] = []

    for entry in raw_items:
        data = entry.get("data", entry)
        if not isinstance(data, dict):
            continue
        key = str(data.get("key") or entry.get("key") or "")
        item_type = str(data.get("itemType") or "")
        if item_type == "attachment":
            parent = str(data.get("parentItem") or "")
            if parent and str(data.get("contentType") or "") == "application/pdf" and key:
                pdfs_by_parent.setdefault(parent, key)
            continue
        if item_type == "note":
            continue
        doi = normalize_doi(str(data.get("DOI") or ""))
        url = str(data.get("url") or "")
        extra = str(data.get("extra") or "")
        arxiv_id = extract_arxiv_id(url) or extract_arxiv_id(extra) or (extract_arxiv_id(doi) if "arxiv" in doi else "")
        tags = [t.get("tag", "") for t in (data.get("tags") or []) if isinstance(t, dict) and t.get("tag")]
        records.append({
            "key": key,
            "title": str(data.get("title") or ""),
            "year": _extract_year_str(data.get("date")),
            "doi": doi,
            "arxiv_id": arxiv_id,
            "url": url,
            "tags": tags,
            "collections": list(data.get("collections") or []),
            "pdf_key": "",
            "raw": entry,
        })

    for rec in records:
        k = rec["key"]
        if k in pdfs_by_parent:
            rec["pdf_key"] = pdfs_by_parent[k]
        elif k:
            try:
                for child in adapter.get_children(k):
                    cdata = child.get("data", child)
                    if (
                        isinstance(cdata, dict)
                        and cdata.get("itemType") == "attachment"
                        and cdata.get("contentType") == "application/pdf"
                    ):
                        rec["pdf_key"] = str(cdata.get("key") or child.get("key") or "")
                        break
            except Exception:
                pass
    return records


def _scan_obsidian_notes(vault_root: Path) -> list[dict[str, Any]]:
    raw_dir = vault_root / "raw"
    if not raw_dir.is_dir() or _is_linked_node(raw_dir):
        return []
    notes: list[dict[str, Any]] = []
    for md_path in sorted(raw_dir.rglob("*.md")):
        if _is_linked_node(md_path):
            continue
        rel_parts = md_path.relative_to(raw_dir).parts
        if any(p == "_archive" or p.startswith("_deleted_") for p in rel_parts):
            continue
        try:
            text = md_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        fm, _body = _parse_frontmatter_dict(text)
        doi = normalize_doi(str(fm.get("doi") or ""))
        url = str(fm.get("url") or "")
        arxiv_id = extract_arxiv_id(str(fm.get("arxiv_id") or "") or url or (doi if "arxiv" in doi else ""))
        cluster = rel_parts[0] if len(rel_parts) > 1 else str(fm.get("topic_cluster") or "")
        notes.append({
            "path": md_path,
            "slug": md_path.stem,
            "cluster": cluster,
            "title": str(fm.get("title") or md_path.stem),
            "year": _extract_year_str(fm.get("year")),
            "doi": doi,
            "arxiv_id": arxiv_id,
            "url": url,
            "zotero_key": str(fm.get("zotero-key") or fm.get("zotero_key") or ""),
            "status": str(fm.get("status") or ""),
            "text": text,
        })
    return notes


def _scan_workspace_sources(project_root: Path) -> list[dict[str, Any]]:
    corpus: list[dict[str, Any]] = []
    for folder_name in ("sources", ".research"):
        folder = project_root / folder_name
        if not folder.is_dir() or _is_linked_node(folder):
            continue
        for fpath in sorted(folder.rglob("*")):
            if not fpath.is_file() or _is_linked_node(fpath):
                continue
            ext = fpath.suffix.lower()
            if ext not in (".md", ".txt", ".json", ".yml", ".yaml"):
                continue
            try:
                content = fpath.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            fm, _ = _parse_frontmatter_dict(content) if ext == ".md" else ({}, content)
            corpus.append({
                "path": fpath,
                "slug": fpath.stem,
                "title": str(fm.get("title") or fpath.stem),
                "doi": normalize_doi(str(fm.get("doi") or "")),
                "arxiv_id": extract_arxiv_id(str(fm.get("arxiv_id") or "") or content[:500]),
                "year": _extract_year_str(fm.get("year")),
                "text": content,
            })
    return corpus


def _independent_passages(text: str) -> list[str]:
    """Exclude metadata and Hub's own citation echoes, leaving the note untouched."""
    _, body = _parse_frontmatter_dict(text)
    # _render_new_paper_note adds a bibliographic header even when no text was read.
    body = re.sub(
        r"\A\s*# [^\n]+\n\n\*\*Authors:\*\* [^\n]+\n\*\*Year:\*\* [^\n]+\n"
        r"(?:\*\*DOI:\*\* [^\n]+\n)?", "", body, count=1,
    )
    # Split instead of joining the two sides into an invented contiguous quote.
    parts = re.split(r"<!-- research-hub:citation-usage:[^:\n]+:start -->", body)
    passages = [parts[0]]
    for part in parts[1:]:
        tail = re.split(r"<!-- research-hub:citation-usage:[^:\n]+:end -->", part, maxsplit=1)
        if len(tail) == 2:
            passages.append(tail[1])
    return [p for p in passages if p.strip()]


def _normalize_quote_text(text: str) -> str:
    # Preserve script, units, exponents, signs, case and comparison operators.
    return " ".join(unicodedata.normalize("NFC", text).split())


def _check_quote_against_sources(quote: str, source_texts: list[str]) -> bool | None:
    if not quote or not quote.strip() or not source_texts:
        return None
    norm_quote = _normalize_quote_text(quote)
    if not any(c.isalnum() for c in norm_quote):
        return False
    # Avoid partial words and numeric fragments without requiring whitespace in CJK.
    before = r"(?<![A-Za-z0-9_])" if norm_quote[0].isascii() and norm_quote[0].isalnum() else ""
    after = r"(?![A-Za-z0-9_])" if norm_quote[-1].isascii() and norm_quote[-1].isalnum() else ""
    if norm_quote[0].isdigit():
        before += r"(?<![+−.,-])(?<![+−-] )"
    elif re.match(r"[.,]\d", norm_quote):
        before += r"(?<![\d+−-])(?<![+−-] )"
    if norm_quote[-1].isdigit():
        after += r"(?![.,]\d|[%‰])"
    pattern = re.compile(before + re.escape(norm_quote) + after)
    return any(pattern.search(_normalize_quote_text(src)) for src in source_texts)


def _load_enrichment_packet(enrichment: dict[str, Any] | Path | str | None) -> dict[str, Any]:
    if enrichment is None:
        return {}
    if isinstance(enrichment, dict):
        return dict(enrichment)
    raw_p = Path(enrichment).expanduser()
    if _has_any_linked_ancestor(raw_p) or _is_linked_node(raw_p):
        raise ValidationError(f"Enrichment file must not be or traverse a symlink/junction: {raw_p}")
    if not raw_p.exists() or not raw_p.is_file():
        raise FileNotFoundError(f"Enrichment file not found: {raw_p}")
    text = raw_p.read_text(encoding="utf-8")
    if raw_p.suffix.lower() in (".yml", ".yaml"):
        loaded = yaml.safe_load(text) or {}
    else:
        loaded = json.loads(text)
    if not isinstance(loaded, dict):
        raise ValueError("Enrichment packet must be a JSON/YAML mapping")
    return loaded


def _run_online_verify(
    *,
    doi: str = "",
    arxiv_id: str = "",
    title: str = "",
    authors: list[str] | None = None,
    year: int | None = None,
    verify_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    if verify_fn is not None:
        try:
            sig = inspect.signature(verify_fn)
            kwargs: dict[str, Any] = {}
            for pname in sig.parameters:
                if pname == "doi":
                    kwargs["doi"] = doi
                elif pname == "arxiv_id":
                    kwargs["arxiv_id"] = arxiv_id
                elif pname == "title":
                    kwargs["title"] = title
                elif pname == "authors":
                    kwargs["authors"] = authors or []
                elif pname == "year":
                    kwargs["year"] = year
            res = verify_fn(**kwargs) if kwargs else verify_fn(doi or arxiv_id or title)
        except Exception as exc:
            return {"ok": False, "source": "custom", "reason": str(exc), "resolved_url": ""}
        if isinstance(res, dict):
            return {
                "ok": bool(res.get("ok", False)),
                "source": str(res.get("source", "custom")),
                "reason": str(res.get("reason", "")),
                "resolved_url": str(res.get("resolved_url", "")),
            }
        return {
            "ok": bool(getattr(res, "ok", res)),
            "source": str(getattr(res, "source", "custom")),
            "reason": str(getattr(res, "reason", "")),
            "resolved_url": str(getattr(res, "resolved_url", "")),
        }

    from research_hub.verify import verify_arxiv, verify_doi, verify_paper

    if doi:
        r = verify_doi(doi)
    elif arxiv_id:
        r = verify_arxiv(arxiv_id)
    elif title:
        r = verify_paper(title, authors=authors or [], year=year)
    else:
        return {"ok": False, "source": "unresolved", "reason": "no_identifier_or_title", "resolved_url": ""}
    return {
        "ok": bool(r.ok),
        "source": r.source,
        "reason": r.reason,
        "resolved_url": r.resolved_url,
    }


def _assessment_matches_ref(
    item: dict[str, Any],
    occ: dict[str, Any],
    ref: dict[str, Any] | None,
) -> bool:
    ckey = str(occ.get("cite_key") or "").strip()
    ref_id = str(ref.get("ref_id") or "").strip() if ref else ""
    ref_key_val = str(ref.get("ref_key") or ref_id).strip() if ref else ""
    ref_ckey = str(ref.get("cite_key") or "").strip() if ref else ""
    ref_doi = normalize_doi(str(ref.get("doi") or "")) if ref else ""
    ref_title = normalize_title_unicode(str(ref.get("title") or "")) if ref else ""

    item_ref_id = str(item.get("ref_id") or "").strip()
    if item_ref_id and ref_id and item_ref_id == ref_id:
        return True

    item_ckey = str(item.get("cite_key") or "").strip()
    if item_ckey and ((ckey and item_ckey == ckey) or (ref_ckey and item_ckey == ref_ckey)):
        return True

    item_ref_key = str(item.get("ref_key") or "").strip()
    if item_ref_key:
        candidate_keys = {k for k in (ref_id, ref_key_val, ckey, ref_ckey) if k}
        if item_ref_key in candidate_keys:
            return True

    if item.get("doi") and ref_doi and normalize_doi(str(item.get("doi"))) == ref_doi:
        return True

    if item.get("title") and ref_title:
        if fuzz.token_set_ratio(normalize_title_unicode(str(item.get("title"))), ref_title) >= 88:
            return True

    return False


def _match_assessment(
    occ: dict[str, Any],
    ref: dict[str, Any] | None,
    assessments: list[dict[str, Any]],
) -> dict[str, Any] | None:
    occ_id = str(occ.get("occurrence_id") or "").strip()
    occ_section = str(occ.get("manuscript_section") or "").strip().casefold()

    for item in assessments:
        if not isinstance(item, dict):
            continue
        if item.get("occurrence_id") and str(item.get("occurrence_id")).strip() == occ_id:
            return item

    if occ_section:
        for item in assessments:
            if not isinstance(item, dict) or item.get("occurrence_id"):
                continue
            item_section = str(item.get("manuscript_section") or "").strip().casefold()
            if item_section and item_section == occ_section and _assessment_matches_ref(item, occ, ref):
                return item

    for item in assessments:
        if not isinstance(item, dict) or item.get("occurrence_id"):
            continue
        item_section = str(item.get("manuscript_section") or "").strip()
        if item_section:
            continue
        if _assessment_matches_ref(item, occ, ref):
            return item

    return None


def _build_bibtex_entry(ref: dict[str, Any]) -> str:
    cite_key = re.sub(r"[^A-Za-z0-9_:-]+", "", str(ref.get("cite_key") or ref.get("ref_id") or "ref"))
    if not cite_key:
        cite_key = "ref"
    entry_type = str(ref.get("entry_type") or "article").lower()
    if entry_type not in {"article", "inproceedings", "book", "misc", "phdthesis", "techreport"}:
        entry_type = "article"
    lines = [f"@{entry_type}{{{cite_key},"]
    if ref.get("title"):
        lines.append(f"  title = {{{ref['title']}}},")
    if ref.get("authors"):
        lines.append(f"  author = {{{' and '.join(ref['authors'])}}},")
    if ref.get("year"):
        lines.append(f"  year = {{{ref['year']}}},")
    if ref.get("venue"):
        field_name = "booktitle" if entry_type == "inproceedings" else "journal"
        lines.append(f"  {field_name} = {{{ref['venue']}}},")
    if ref.get("doi"):
        lines.append(f"  doi = {{{ref['doi']}}},")
    if ref.get("arxiv_id"):
        lines.append(f"  eprint = {{{ref['arxiv_id']}}},")
        lines.append("  archivePrefix = {arXiv},")
    if ref.get("url"):
        lines.append(f"  url = {{{ref['url']}}},")
    lines.append("}")
    return "\n".join(lines)


def _render_citation_audit_md(report: dict[str, Any]) -> str:
    slug = report["manuscript_slug"]
    summary = report["summary"]
    review = citation_review_summary(report)
    target = f" [{review['first_occurrence']}]" if review["first_occurrence"] else ""
    lines: list[str] = [
        f"# Citation Audit — {slug}",
        "",
        f"**Next check{target}** — {review['next_action']}",
        "",
        f"- **Manuscript:** `{report['manuscript_path']}`",
        f"- **Generated:** `{report['generated_at']}`",
        f"- **Occurrences:** {summary['total_occurrences']} | **References:** {summary['total_references']}",
        f"- **Cited not in references:** {summary['cited_not_in_references']} | **Uncited references:** {summary['uncited_references']}",
        f"- **Local quote matches:** {summary['quote_matches']} | **Quote warnings:** {summary['quote_warnings']}",
        "- A match may come from a note. Check the original passage before accepting a claim.",
        "",
    ]
    if report["cited_not_in_references"]:
        lines.append("## Cited Not in References")
        lines.append("")
        for item in report["cited_not_in_references"]:
            lines.append(f"- `{item['raw_citation']}` ({item['manuscript_section']}): {item['sentence']}")
        lines.append("")

    if report["uncited_references"]:
        lines.append("## Uncited References")
        lines.append("")
        for item in report["uncited_references"]:
            lines.append(f"- `{item['ref_id']}`: {item.get('title') or '(untitled)'} ({item.get('year') or 'n.d.'})")
        lines.append("")

    by_cat: dict[str, list[dict[str, Any]]] = {c: [] for c in CITATION_CATEGORIES}
    for occ in report["occurrences"]:
        cat = occ.get("category") if occ.get("category") in by_cat else "background_framing"
        by_cat[cat].append(occ)

    lines.append("## Citations by Role Category")
    lines.append("")
    for cat in CITATION_CATEGORIES:
        items = by_cat[cat]
        lines.append(f"### {cat} ({len(items)})")
        lines.append("")
        if not items:
            lines.append("_None_")
            lines.append("")
            continue
        lines.append("| Occurrence | Ref / Key | Section | Cited Aspect | Verdict | Local quote match | Locator |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for occ in items:
            ref_label = occ.get("ref_id") or occ.get("cite_key") or occ.get("raw_citation")
            sec = str(occ.get("manuscript_section") or "").replace("|", "\\|")
            aspect = str(occ.get("cited_aspect") or "").replace("|", "\\|")
            verdict = str(occ.get("verdict") or "unverified_no_fulltext")
            qv = occ.get("quote_verified")
            qv_str = "true" if qv is True else ("false" if qv is False else "n/a")
            loc = str(occ.get("section_locator") or (f"p. {occ['pdf_page']}" if occ.get("pdf_page") else occ.get("locator") or ""))
            lines.append(f"| {occ['occurrence_id']} | {ref_label} | {sec} | {aspect} | {verdict} | {qv_str} | {loc} |")
        lines.append("")

    if report["candidate_additions"]:
        lines.append("## Candidate Additions")
        lines.append("")
        lines.append("| ID | Category | Target Section | Title | DOI / arXiv | Approved |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for cand in report["candidate_additions"]:
            ident = cand.get("doi") or cand.get("arxiv_id") or "missing"
            lines.append(
                f"| {cand.get('candidate_id', '')} | {cand.get('category', '')} | "
                f"{cand.get('target_section', '')} | {cand.get('title', '')} | {ident} | "
                f"{'yes' if cand.get('approved') else 'no'} |"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _discover_default_manuscript(project_root: Path) -> Path | None:
    candidates: list[Path] = []
    for folder in (project_root / "manuscript", project_root / "drafts", project_root):
        if not folder.is_dir() or _is_linked_node(folder):
            continue
        for ext in MANUSCRIPT_EXTENSIONS:
            for p in sorted(folder.glob(f"*{ext}")):
                if p.is_file() and not _is_linked_node(p) and p.name.lower() not in {"readme.md", "decisions.md", "open_questions.md", "run_log.md"}:
                    candidates.append(p)
        if candidates:
            break
    return candidates[0] if len(candidates) == 1 else None


def verify_manuscript_citations(
    project_root: Path | str,
    manuscript: Path | str | None = None,
    *,
    bib: Path | str | None = None,
    manuscript_slug: str | None = None,
    zotero_mode: str = "auto",
    obsidian_mode: str = "auto",
    obsidian_vault: Path | str | None = None,
    zotero_client: Any = None,
    verify_online: bool = False,
    enrichment: dict[str, Any] | Path | str | None = None,
    write_local: bool = False,
    inputs_only: bool = False,
    verify_fn: Callable[..., Any] | None = None,
    cfg: Any = None,
) -> dict[str, Any]:
    """Verify manuscript citations against Zotero, Obsidian, local corpus, and optional enrichment."""
    if inputs_only:
        if manuscript is None or not str(manuscript).strip():
            return {"ok": False, "error_input": "manuscript",
                    "error": "Supply the manuscript to check with inputs_only."}
        if (verify_online or obsidian_vault is not None or zotero_client is not None
                or zotero_mode not in {"auto", "off"} or obsidian_mode not in {"auto", "off"}):
            return {"ok": False, "error": "inputs_only cannot use online verification or connectors."}
        zotero_mode = obsidian_mode = "off"
    backends = detect_citation_backends(
        project_root,
        zotero_mode=zotero_mode,
        obsidian_mode=obsidian_mode,
        obsidian_vault=obsidian_vault,
        zotero_client=zotero_client,
        cfg=cfg,
    )
    if not backends.ok:
        return {
            "ok": False,
            "error": backends.error,
            "backends": backends.to_dict(),
        }

    root_resolved = Path(project_root).expanduser().resolve()
    # A stdio host can launch from any directory. Anchor each named input
    # to this project without resolving away links before file validation.
    if bib is not None and str(bib).strip():
        bib = root_resolved / Path(bib).expanduser()
    if isinstance(enrichment, (str, Path)):
        enrichment = root_resolved / Path(enrichment).expanduser()
    ms_path: Path | None
    if manuscript is not None and str(manuscript).strip():
        ms_path = root_resolved / Path(manuscript).expanduser()
    else:
        ms_path = _discover_default_manuscript(root_resolved)
        if ms_path is None:
            return {
                "ok": False,
                "error_input": "manuscript",
                "error": "No manuscript specified and could not uniquely auto-discover one under project_root.",
                "backends": backends.to_dict(),
            }

    extracted = extract_manuscript_citations(ms_path, bib_path=bib, discover_bib=not inputs_only)
    if not extracted.get("ok"):
        return {
            "ok": False,
            "error_input": extracted.get("error_input", "manuscript"),
            "error": extracted.get("error", "Extraction failed"),
            "backends": backends.to_dict(),
        }

    try:
        slug = _resolve_manuscript_slug(Path(extracted["manuscript_path"]), manuscript_slug)
    except ValidationError as exc:
        return {"ok": False, "error": str(exc), "backends": backends.to_dict()}

    try:
        packet = _load_enrichment_packet(enrichment)
    except Exception as exc:
        return {"ok": False, "error_input": "enrichment",
                "error": f"Failed to load enrichment packet: {exc}", "backends": backends.to_dict()}

    # Index Zotero, Obsidian, and local workspace sources
    zotero_records: list[dict[str, Any]] = []
    zot_adapter: _ZoteroAdapter | None = None
    if backends.zotero.available and backends.zotero.client is not None:
        zot_adapter = _ZoteroAdapter(backends.zotero.client)
        try:
            zotero_records = _index_zotero_library(zot_adapter)
        except Exception as exc:
            extracted["warnings"].append(f"Zotero index lookup failed: {exc}")

    obsidian_notes: list[dict[str, Any]] = []
    if backends.obsidian.available and backends.obsidian.vault_root is not None:
        obsidian_notes = _scan_obsidian_notes(backends.obsidian.vault_root)

    workspace_sources = [] if inputs_only else _scan_workspace_sources(root_resolved)

    ref_by_id: dict[str, dict[str, Any]] = {}
    ref_local_texts: dict[str, list[str]] = {}
    warnings: list[str] = list(extracted["warnings"])

    for ref in extracted["references"]:
        rid = ref["ref_id"]
        ref["ref_key"] = rid
        ref["in_bibliography"] = True
        ref["in_text_count"] = len(ref.get("occurrence_ids") or [])
        ref_by_id[rid] = ref
        texts: list[str] = []

        # Match Zotero
        zot_hit = next((zr for zr in zotero_records if _ref_matches_record(ref, zr)), None)
        if not zot_hit and zot_adapter is not None and not zotero_records:
            q = ref.get("doi") or ref.get("title") or ""
            if q:
                try:
                    searched = zot_adapter.search(str(q)[:80])
                    if searched:
                        for entry in searched:
                            data = entry.get("data", entry)
                            if not isinstance(data, dict):
                                continue
                            cand_rec = {
                                "key": str(data.get("key") or entry.get("key") or ""),
                                "title": str(data.get("title") or ""),
                                "year": _extract_year_str(data.get("date")),
                                "doi": normalize_doi(str(data.get("DOI") or "")),
                                "arxiv_id": extract_arxiv_id(str(data.get("url") or "")),
                                "url": str(data.get("url") or ""),
                                "tags": [t.get("tag", "") for t in (data.get("tags") or []) if isinstance(t, dict)],
                                "collections": list(data.get("collections") or []),
                                "pdf_key": "",
                            }
                            if _ref_matches_record(ref, cand_rec):
                                if cand_rec["key"]:
                                    for ch in zot_adapter.get_children(cand_rec["key"]):
                                        cdata = ch.get("data", ch)
                                        if isinstance(cdata, dict) and cdata.get("contentType") == "application/pdf":
                                            cand_rec["pdf_key"] = str(cdata.get("key") or ch.get("key") or "")
                                            break
                                zot_hit = cand_rec
                                break
                except Exception:
                    pass
        ref["zotero_item_key"] = zot_hit["key"] if zot_hit else ""
        ref["zotero_pdf_key"] = zot_hit["pdf_key"] if zot_hit else ""
        ref["zotero_matched"] = bool(zot_hit)

        # Match Obsidian
        obs_hit = next((on for on in obsidian_notes if _ref_matches_record(ref, on)), None)
        if not obs_hit and zot_hit and zot_hit["key"]:
            obs_hit = next((on for on in obsidian_notes if on["zotero_key"] == zot_hit["key"] and _identifier_match(ref, on) is not False), None)
        ref["obsidian_path"] = str(obs_hit["path"]) if obs_hit else ""
        ref["obsidian_slug"] = obs_hit["slug"] if obs_hit else ""
        ref["obsidian_cluster"] = obs_hit["cluster"] if obs_hit else ""
        ref["obsidian_status"] = obs_hit["status"] if obs_hit else ""
        ref["obsidian_matched"] = bool(obs_hit)
        if obs_hit and obs_hit.get("text"):
            texts.extend(_independent_passages(obs_hit["text"]))

        # Match workspace sources/.research
        for ws_src in workspace_sources:
            if _identifier_match(ref, ws_src) is False:
                continue
            if _ref_matches_record(ref, ws_src) or (
                obs_hit and ws_src["slug"] == obs_hit["slug"]
            ) or (
                ref.get("cite_key") and ref["cite_key"].lower() == ws_src["slug"].lower()
            ):
                if ws_src.get("text"):
                    texts.extend(_independent_passages(ws_src["text"]))

        ref_local_texts[rid] = texts
        ref["has_local_text"] = bool(texts)
        # A note, extract or attachment key alone cannot establish completeness.
        ref["has_local_fulltext"] = None if texts else False

        if verify_online:
            yr_int = int(ref["year"][:4]) if ref.get("year") and ref["year"][:4].isdigit() else None
            online_res = _run_online_verify(
                doi=ref.get("doi", ""),
                arxiv_id=ref.get("arxiv_id", ""),
                title=ref.get("title", ""),
                authors=ref.get("authors") or [],
                year=yr_int,
                verify_fn=verify_fn,
            )
            ref["online_verification"] = online_res
            ref["verified_online"] = bool(online_res.get("ok"))
        else:
            ref["online_verification"] = None
            ref["verified_online"] = None

    raw_assessments = packet.get("assessments") or []
    assessments = list(raw_assessments) if isinstance(raw_assessments, list) else []
    quote_warnings = 0

    for occ in extracted["occurrences"]:
        ref = ref_by_id.get(occ["ref_id"]) if occ.get("ref_id") else None
        assessment = _match_assessment(occ, ref, assessments)
        if assessment and ref:
            valid_keys = {ref["ref_id"], ref.get("cite_key"), occ.get("cite_key")}
            stale_key = any(
                assessment.get(key) and str(assessment[key]).strip() not in valid_keys
                for key in ("ref_id", "ref_key", "cite_key")
            )
            section = str(assessment.get("manuscript_section") or "").strip().casefold()
            stale_section = section and section != occ["manuscript_section"].strip().casefold()
            if stale_key or stale_section or _identifier_match(assessment, ref) is False:
                warnings.append(f"Ignored assessment with conflicting reference or section for {occ['occurrence_id']}")
                assessment = None
        if not ref:
            # A positional ID from an enrichment packet cannot resolve a missing citation.
            assessment = None

        verdict = "unverified_no_fulltext"
        evidence_quote = ""
        pdf_page: int | str | None = None
        section_locator = ""
        revision_note = ""
        quote_verified: bool | None = None

        if assessment is not None:
            raw_verdict = str(assessment.get("verdict") or "").strip()
            if raw_verdict in VALID_VERDICTS:
                verdict = raw_verdict
            elif raw_verdict:
                warnings.append(f"Invalid verdict {raw_verdict!r} for {occ['occurrence_id']}; defaulting to nuance_needed")
                verdict = "nuance_needed"
            cat_override = str(assessment.get("category") or "").strip()
            if cat_override in CITATION_CATEGORIES:
                occ["category"] = cat_override
            aspect_override = str(assessment.get("cited_aspect") or "").strip()
            if aspect_override:
                occ["cited_aspect"] = aspect_override
            evidence_quote = str(assessment.get("evidence_quote") or "").strip()
            pdf_page = assessment.get("pdf_page")
            section_locator = str(assessment.get("section_locator") or "").strip()
            revision_note = str(assessment.get("revision_note") or "").strip()

            local_texts = ref_local_texts.get(ref["ref_id"], []) if ref else []
            if evidence_quote:
                quote_verified = _check_quote_against_sources(evidence_quote, local_texts)
                if quote_verified is None:
                    quote_warnings += 1
                    warnings.append(f"No local text to check the quote for {occ['occurrence_id']}")
                    if verdict == "supported":
                        verdict = "unverified_no_fulltext"
                elif not quote_verified:
                    quote_warnings += 1
                    warn_msg = (
                        f"Quote verification failed for {ref['ref_id']} ({occ['occurrence_id']}): "
                        "evidence_quote not found in local source text"
                    )
                    if verdict == "supported":
                        verdict = "nuance_needed"
                        warn_msg += "; downgraded verdict from 'supported' to 'nuance_needed'"
                    warnings.append(warn_msg)

        occ["ref_key"] = (ref["ref_id"] if ref else None) or occ.get("cite_key") or occ.get("raw_citation") or occ["occurrence_id"]
        occ["verdict"] = verdict
        occ["evidence_quote"] = evidence_quote
        occ["pdf_page"] = pdf_page
        occ["section_locator"] = section_locator
        occ["revision_note"] = revision_note
        occ["quote_verified"] = quote_verified
        occ["zotero_item_key"] = ref.get("zotero_item_key", "") if ref else ""
        occ["zotero_pdf_key"] = ref.get("zotero_pdf_key", "") if ref else ""
        occ["obsidian_slug"] = ref.get("obsidian_slug", "") if ref else ""
        occ["obsidian_note"] = ref.get("obsidian_path", "") if ref else ""

    raw_candidates = packet.get("candidate_additions") or []
    candidate_additions: list[dict[str, Any]] = []
    for idx, cand in enumerate(raw_candidates if isinstance(raw_candidates, list) else []):
        if not isinstance(cand, dict):
            continue
        cat = str(cand.get("category") or "background_framing").strip()
        if cat not in CITATION_CATEGORIES:
            cat = "background_framing"
        candidate_additions.append({
            "candidate_id": str(cand.get("candidate_id") or f"cand-{idx + 1}"),
            "target_section": str(cand.get("target_section") or ""),
            "target_claim": str(cand.get("target_claim") or ""),
            "category": cat,
            "cited_aspect": str(cand.get("cited_aspect") or cand.get("rationale") or cand.get("title") or "proposed addition"),
            "rationale": str(cand.get("rationale") or ""),
            "title": str(cand.get("title") or "Untitled Candidate"),
            "authors": list(cand.get("authors") or []),
            "year": str(cand.get("year") or ""),
            "venue": str(cand.get("venue") or ""),
            "doi": normalize_doi(str(cand.get("doi") or "")),
            "arxiv_id": extract_arxiv_id(str(cand.get("arxiv_id") or "") or str(cand.get("url") or "")),
            "url": str(cand.get("url") or ""),
            "pdf_url": str(cand.get("pdf_url") or ""),
            "approved": False,  # An enrichment packet proposes additions only.
        })

    by_category_counts = {
        cat: sum(1 for o in extracted["occurrences"] if o.get("category") == cat)
        for cat in CITATION_CATEGORIES
    }
    verdict_counts = {
        v: sum(1 for o in extracted["occurrences"] if o.get("verdict") == v)
        for v in VALID_VERDICTS
    }
    report: dict[str, Any] = {
        "ok": True,
        "schema_version": "citation_audit.v1",
        "generated_at": _utc_now_iso(),
        "project_root": str(root_resolved),
        "manuscript_path": extracted["manuscript_path"],
        "manuscript_slug": slug,
        "format": extracted["format"],
        "backends": backends.to_dict(),
        "sections": extracted["sections"],
        "references": extracted["references"],
        "occurrences": extracted["occurrences"],
        "citations": [dict(o) for o in extracted["occurrences"]],
        "cited_not_in_references": extracted["cited_not_in_references"],
        "uncited_references": extracted["uncited_references"],
        "bidirectional": {
            "cited_not_in_references": [
                str(c.get("raw_citation") or c.get("cite_key") or c.get("occurrence_id"))
                for c in extracted["cited_not_in_references"]
            ],
            "uncited_references": [
                str(u.get("ref_id") or u.get("cite_key") or u.get("title"))
                for u in extracted["uncited_references"]
            ],
        },
        "candidate_additions": candidate_additions,
        "quarantined_items": [],
        "warnings": warnings,
        "summary": {
            "total_occurrences": len(extracted["occurrences"]),
            "total_citations": len(extracted["occurrences"]),
            "total_references": len(extracted["references"]),
            "unique_references": len(extracted["references"]),
            "supported": verdict_counts.get("supported", 0),
            "nuance_needed": verdict_counts.get("nuance_needed", 0),
            "contradicted": verdict_counts.get("contradicted", 0),
            "unverified_no_fulltext": verdict_counts.get("unverified_no_fulltext", 0),
            "cited_not_in_references": len(extracted["cited_not_in_references"]),
            "uncited_references": len(extracted["uncited_references"]),
            "zotero_matched": sum(1 for r in extracted["references"] if r.get("zotero_matched")),
            "obsidian_matched": sum(1 for r in extracted["references"] if r.get("obsidian_matched")),
            "quote_warnings": quote_warnings,
            "quote_matches": sum(o["quote_verified"] is True for o in extracted["occurrences"]),
            "candidate_additions": len(candidate_additions),
            "quarantined_items": 0,
            "by_category": by_category_counts,
        },
        "written_files": [],
    }

    if write_local:
        try:
            paper_dir = safe_join(root_resolved, ".paper", reject_symlinks=True)
            yml_path = safe_join(root_resolved, ".paper", "citation_audit.yml", reject_symlinks=True)
            md_path = safe_join(root_resolved, ".paper", "citation_audit.md", reject_symlinks=True)
            bib_out_path = safe_join(root_resolved, ".paper", "manuscript_citations.bib", reject_symlinks=True)
            paper_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(yml_path, yaml.safe_dump(report, allow_unicode=True, sort_keys=False))
            atomic_write_text(md_path, _render_citation_audit_md(report))
            bib_body = "\n\n".join(_build_bibtex_entry(r) for r in extracted["references"])
            atomic_write_text(bib_out_path, (bib_body + "\n") if bib_body else "")
            report["written_files"] = [str(yml_path), str(md_path), str(bib_out_path)]
        except Exception as exc:
            report["ok"] = False
            report["error"] = f"Failed to write .paper/ audit artifacts safely: {exc}"

    return report


# ---------------------------------------------------------------------------
# Sync: Authenticity Gate, Obsidian & Zotero Managed Updates, Clean
# ---------------------------------------------------------------------------

def _parse_approve_candidates(approve_candidates: list[str] | str | None) -> tuple[bool, set[str]]:
    if approve_candidates is None:
        return False, set()
    if isinstance(approve_candidates, str):
        stripped = approve_candidates.strip()
        if not stripped:
            return False, set()
        if stripped.lower() == "all":
            return True, set()
        return False, {tok.strip() for tok in stripped.split(",") if tok.strip()}
    ids = {str(x).strip() for x in approve_candidates if str(x).strip()}
    if len(ids) == 1 and next(iter(ids)).lower() == "all":
        return True, set()
    return False, ids


def _authenticity_check_for_creation(
    item: dict[str, Any],
    *,
    offline_trust_identifiers: bool,
    verify_identifier_fn: Callable[..., Any] | None,
) -> tuple[bool, str]:
    doi = normalize_doi(str(item.get("doi") or ""))
    arxiv_id = extract_arxiv_id(str(item.get("arxiv_id") or "") or str(item.get("url") or ""))
    if not doi and not arxiv_id:
        return False, "missing_identifier: DOI or arXiv ID required before creating new Zotero/Obsidian item"
    if offline_trust_identifiers:
        return True, "offline_trust_identifiers"
    yr_int = int(str(item.get("year"))[:4]) if item.get("year") and str(item.get("year"))[:4].isdigit() else None
    res = _run_online_verify(
        doi=doi,
        arxiv_id=arxiv_id,
        title=str(item.get("title") or ""),
        authors=list(item.get("authors") or []),
        year=yr_int,
        verify_fn=verify_identifier_fn,
    )
    if res.get("ok"):
        return True, f"verified:{res.get('source', 'online')}"
    return False, f"verification_failed:{res.get('reason') or 'unresolved'}"


def _managed_block_markers(manuscript_slug: str) -> tuple[str, str]:
    return (
        f"<!-- research-hub:citation-usage:{manuscript_slug}:start -->",
        f"<!-- research-hub:citation-usage:{manuscript_slug}:end -->",
    )


def _render_obsidian_usage_block(
    manuscript_slug: str,
    occs: list[dict[str, Any]],
    *,
    zotero_item_key: str = "",
    zotero_pdf_key: str = "",
) -> str:
    start_m, end_m = _managed_block_markers(manuscript_slug)
    lines = [
        start_m,
        f"### Citation Usage in `{manuscript_slug}`",
        "",
    ]
    for occ in occs:
        sec = occ.get("manuscript_section") or "Unknown"
        cat = occ.get("category") or "background_framing"
        aspect = occ.get("cited_aspect") or ""
        verdict = occ.get("verdict") or "unverified_no_fulltext"
        lines.append(f"- **Section:** {sec} | **Role:** `{cat}` | **Verdict:** `{verdict}`")
        if aspect:
            lines.append(f"  - **Aspect:** {aspect}")
        if occ.get("evidence_quote"):
            page_str = f" (p. {occ['pdf_page']})" if occ.get("pdf_page") else ""
            lines.append(f"  - **Quote{page_str}:** \"{occ['evidence_quote']}\"")
        if zotero_item_key:
            lines.append(f"  - Zotero: `zotero://select/library/items/{zotero_item_key}`")
        if zotero_pdf_key:
            page_q = f"?page={occ['pdf_page']}" if occ.get("pdf_page") else ""
            lines.append(f"  - PDF: `zotero://open-pdf/library/items/{zotero_pdf_key}{page_q}`")
    lines.append(end_m)
    return "\n".join(lines)


def _upsert_managed_block(text: str, manuscript_slug: str, block_content: str) -> tuple[str, bool]:
    start_m, end_m = _managed_block_markers(manuscript_slug)
    pattern = re.compile(re.escape(start_m) + r".*?" + re.escape(end_m), re.DOTALL)
    if pattern.search(text):
        new_text = pattern.sub(lambda _m: block_content, text, count=1)
    else:
        sep = "\n\n" if text and not text.endswith("\n\n") else ("\n" if text and not text.endswith("\n") else "")
        new_text = f"{text.rstrip()}{sep}{block_content}\n"
    return new_text, new_text != text


def _strip_managed_block(text: str, manuscript_slug: str) -> tuple[str, bool]:
    start_m, end_m = _managed_block_markers(manuscript_slug)
    pattern = re.compile(r"\n{0,2}" + re.escape(start_m) + r".*?" + re.escape(end_m) + r"\n?", re.DOTALL)
    if not pattern.search(text):
        return text, False
    cleaned = pattern.sub("\n", text).rstrip() + "\n"
    return cleaned, cleaned != text


def _render_new_paper_note(
    item: dict[str, Any],
    *,
    cluster_slug: str,
    zotero_key: str,
    usage_block: str,
) -> str:
    title = str(item.get("title") or "Untitled").replace('"', "'")
    authors = list(item.get("authors") or [])
    author_str = "; ".join(authors) if authors else "Unknown"
    year = _extract_year_str(item.get("year"))
    doi = normalize_doi(str(item.get("doi") or ""))
    arxiv_id = extract_arxiv_id(str(item.get("arxiv_id") or "") or str(item.get("url") or ""))
    venue = str(item.get("venue") or "").replace('"', "'")
    ingested_at = _utc_now_iso()
    fm = {
        "title": title,
        "authors": author_str,
        "year": int(year) if year.isdigit() else None,
        "journal": venue,
        "doi": doi,
        "arxiv_id": arxiv_id,
        "zotero-key": zotero_key,
        "topic_cluster": cluster_slug,
        "tags": [f"topic:{cluster_slug}"],
        "status": "cited",
        "verified": True,
        "ingested_at": ingested_at,
    }
    fm_str = yaml.safe_dump(fm, default_flow_style=False, allow_unicode=True, sort_keys=False).rstrip()
    return (
        f"---\n{fm_str}\n---\n\n"
        f"# {title}\n\n"
        f"**Authors:** {author_str}\n"
        f"**Year:** {year or 'n.d.'}\n"
        f"{'**DOI:** ' + doi if doi else ''}\n\n"
        f"{usage_block}\n"
    )


def _render_citation_map_md(manuscript_slug: str, entries: list[dict[str, Any]]) -> str:
    lines = [
        f"# Citation Map — `{manuscript_slug}`",
        "",
        f"Generated: `{_utc_now_iso()}`",
        "",
    ]
    by_cat: dict[str, list[dict[str, Any]]] = {c: [] for c in CITATION_CATEGORIES}
    for e in entries:
        cat = e.get("category") if e.get("category") in by_cat else "background_framing"
        by_cat[cat].append(e)

    for cat in CITATION_CATEGORIES:
        cat_items = by_cat[cat]
        lines.append(f"## {cat} ({len(cat_items)})")
        lines.append("")
        if not cat_items:
            lines.append("_None_")
            lines.append("")
            continue
        for item in cat_items:
            slug = item.get("obsidian_slug") or ""
            title = item.get("title") or item.get("ref_id") or "Untitled"
            link = f"[[{slug}|{title}]]" if slug else title
            sec = item.get("manuscript_section") or ""
            aspect = item.get("cited_aspect") or ""
            verdict = item.get("verdict") or "unverified_no_fulltext"
            loc_bits: list[str] = []
            if item.get("pdf_page"):
                loc_bits.append(f"p. {item['pdf_page']}")
            if item.get("section_locator"):
                loc_bits.append(str(item["section_locator"]))
            if item.get("evidence_quote"):
                loc_bits.append(f'"{item["evidence_quote"]}"')
            z_links: list[str] = []
            if item.get("zotero_item_key"):
                z_links.append(f"[Zotero](zotero://select/library/items/{item['zotero_item_key']})")
            if item.get("zotero_pdf_key"):
                pq = f"?page={item['pdf_page']}" if item.get("pdf_page") else ""
                z_links.append(f"[Open PDF](zotero://open-pdf/library/items/{item['zotero_pdf_key']}{pq})")
            z_str = f" | {' · '.join(z_links)}" if z_links else ""
            loc_str = f" | {' — '.join(loc_bits)}" if loc_bits else ""
            lines.append(f"- {link} — *{sec}* | `{verdict}` | {aspect}{loc_str}{z_str}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _build_citations_base_yaml(manuscript_slug: str) -> str:
    payload = {
        "filters": {
            "and": [
                'file.ext == "md"',
                'status == "cited"',
            ]
        },
        "views": [
            {
                "type": "table",
                "name": f"Manuscript Citations ({manuscript_slug})",
                "filters": {"and": ['file.ext == "md"', 'status == "cited"']},
                "order": ["file.name", "title", "year", "status", "doi"],
                "groupBy": {"property": "topic_cluster", "direction": "ASC"},
            },
            {
                "type": "table",
                "name": "Needs Review",
                "filters": {"and": ['file.ext == "md"', 'status != "synthesized"']},
                "order": ["file.name", "title", "status", "verified"],
            },
            {
                "type": "cards",
                "name": "Citation Cards",
                "filters": {"and": ['file.ext == "md"', 'status == "cited"']},
                "order": ["title", "authors", "year", "topic_cluster"],
            },
        ],
    }
    return yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)


def _zotero_owned_note_tag(manuscript_slug: str) -> str:
    return f"research-hub:citation-audit:{manuscript_slug}:v1"


def _render_zotero_note_html(
    manuscript_slug: str,
    occs: list[dict[str, Any]],
    *,
    item_key: str,
    pdf_key: str,
) -> str:
    parts = [f"<h2>Citation Audit — {html.escape(manuscript_slug)}</h2>"]
    ordered = sorted(occs, key=lambda o: (str(o.get("manuscript_section") or ""), str(o.get("occurrence_id") or "")))
    for occ in ordered:
        sec = html.escape(str(occ.get("manuscript_section") or "Unknown"))
        cat = html.escape(str(occ.get("category") or "background_framing"))
        aspect = html.escape(str(occ.get("cited_aspect") or ""))
        sent = html.escape(str(occ.get("sentence") or ""))
        verdict = html.escape(str(occ.get("verdict") or "unverified_no_fulltext"))
        quote = html.escape(str(occ.get("evidence_quote") or ""))
        page = occ.get("pdf_page")
        page_html = f" (p. {html.escape(str(page))})" if page else ""
        parts.append("<hr/>")
        parts.append(
            f"<p><strong>Section:</strong> {sec} | "
            f"<strong>Category:</strong> {cat} | "
            f"<strong>Verdict:</strong> {verdict}</p>"
        )
        if aspect:
            parts.append(f"<p><strong>Cited Aspect:</strong> {aspect}</p>")
        if sent:
            parts.append(f"<p><strong>Manuscript Sentence:</strong> {sent}</p>")
        if quote:
            parts.append(f"<blockquote>{quote}{page_html}</blockquote>")
        elif page:
            parts.append(f"<p><strong>PDF Page:</strong> p. {html.escape(str(page))}</p>")
        links: list[str] = []
        if item_key:
            sel_href = f"zotero://select/library/items/{html.escape(item_key)}"
            links.append(f'<a href="{sel_href}">Select in Zotero</a>')
        if pdf_key:
            page_q = f"?page={html.escape(str(page))}" if page else ""
            pdf_href = f"zotero://open-pdf/library/items/{html.escape(pdf_key)}{page_q}"
            label = f"Open PDF p. {html.escape(str(page))}" if page else "Open PDF"
            links.append(f'<a href="{pdf_href}">{label}</a>')
        if links:
            parts.append(f"<p>{' | '.join(links)}</p>")
    return "\n".join(parts)


def _find_collection_ci(
    collections: list[dict[str, Any]],
    name: str,
    *,
    parent_key: str | bool = False,
) -> str:
    target = name.strip().lower()
    for c in collections:
        data = c.get("data", c)
        if not isinstance(data, dict):
            continue
        cname = str(data.get("name") or "").strip().lower()
        cparent = data.get("parentCollection")
        if parent_key is False:
            parent_match = cparent in (False, None, "")
        else:
            parent_match = cparent == parent_key
        if parent_match and cname == target:
            return str(data.get("key") or c.get("key") or "")
    return ""


def _clean_sync_state(
    backends: CitationBackends,
    manuscript_slug: str,
    *,
    dry_run: bool,
) -> dict[str, Any]:
    obs_actions: list[dict[str, Any]] = []
    zot_actions: list[dict[str, Any]] = []
    warnings: list[str] = []

    if backends.obsidian.available and backends.obsidian.vault_root is not None:
        vault_root = backends.obsidian.vault_root
        for note in _scan_obsidian_notes(vault_root):
            new_text, changed = _strip_managed_block(note["text"], manuscript_slug)
            if changed:
                obs_actions.append({"action": "strip_managed_block", "path": str(note["path"])})
                if not dry_run:
                    safe_note = safe_join(vault_root, *note["path"].relative_to(vault_root).parts, reject_symlinks=True)
                    atomic_write_text(safe_note, new_text)
        ms_dir = safe_join(vault_root, "manuscripts", manuscript_slug, reject_symlinks=True)
        if ms_dir.is_dir():
            obs_actions.append({"action": "remove_manuscript_dir", "path": str(ms_dir)})
            if not dry_run:
                shutil.rmtree(ms_dir)

    if backends.zotero.available and backends.zotero.client is not None:
        if not backends.zotero.write_capable and not dry_run:
            if backends.zotero.mode == "require":
                return {
                    "ok": False,
                    "error": "Zotero clean requires write credentials (ZOTERO_API_KEY and ZOTERO_LIBRARY_ID).",
                }
            warnings.append("Zotero clean skipped: read-only client (missing write credentials).")
        else:
            adapter = _ZoteroAdapter(backends.zotero.client)
            owned_tag = _zotero_owned_note_tag(manuscript_slug)
            ms_tag = f"rh:ms:{manuscript_slug}"
            tagged_items = adapter.search_by_tag(ms_tag)
            for entry in tagged_items:
                data = entry.get("data", entry)
                item_key = str(data.get("key") or entry.get("key") or "")
                if not item_key:
                    continue
                for child in adapter.get_children(item_key):
                    cdata = child.get("data", child)
                    ckey = str(cdata.get("key") or child.get("key") or "")
                    ctags = [t.get("tag") for t in (cdata.get("tags") or []) if isinstance(t, dict)]
                    if cdata.get("itemType") == "note" and owned_tag in ctags and ckey:
                        zot_actions.append({"action": "trash_owned_note", "item_key": item_key, "note_key": ckey})
                        if not dry_run:
                            adapter.delete_item(ckey)
                zot_actions.append({"action": "remove_ms_tag", "item_key": item_key, "tag": ms_tag})
                if not dry_run:
                    adapter.remove_tags(item_key, [ms_tag])

    return {
        "ok": True,
        "dry_run": dry_run,
        "clean": True,
        "manuscript_slug": manuscript_slug,
        "backends": backends.to_dict(),
        "zotero_backup_reminder": ZOTERO_BACKUP_REMINDER if backends.zotero.available else "",
        "obsidian_actions": obs_actions,
        "zotero_actions": zot_actions,
        "quarantined_items": [],
        "warnings": warnings,
    }


def sync_manuscript_citations(
    project_root: Path | str,
    manuscript: Path | str | None = None,
    *,
    bib: Path | str | None = None,
    manuscript_slug: str | None = None,
    zotero_mode: str = "auto",
    obsidian_mode: str = "auto",
    obsidian_vault: Path | str | None = None,
    zotero_client: Any = None,
    enrichment: dict[str, Any] | Path | str | None = None,
    cluster: str | None = None,
    approve_candidates: list[str] | str | None = None,
    attach_pdfs: bool = False,
    offline_trust_identifiers: bool = False,
    verify_identifier_fn: Callable[..., Any] | None = None,
    apply: bool = False,
    dry_run: bool | None = None,
    clean: bool = False,
    cfg: Any = None,
) -> dict[str, Any]:
    """Idempotent 4-mode citation sync to Obsidian and Zotero (dry-run by default)."""
    effective_dry_run = apply is not True or bool(dry_run)

    backends = detect_citation_backends(
        project_root,
        zotero_mode=zotero_mode,
        obsidian_mode=obsidian_mode,
        obsidian_vault=obsidian_vault,
        zotero_client=zotero_client,
        cfg=cfg,
    )
    if not backends.ok:
        return {"ok": False, "error": backends.error, "backends": backends.to_dict()}

    if cluster is not None and str(cluster).strip():
        try:
            target_cluster = validate_slug(str(cluster).strip(), field="cluster")
        except ValidationError as exc:
            return {"ok": False, "error": str(exc), "backends": backends.to_dict()}
    else:
        target_cluster = ""

    if clean:
        try:
            ms_p = Path(manuscript).expanduser() if manuscript else None
            slug = _resolve_manuscript_slug(ms_p, manuscript_slug)
        except ValidationError as exc:
            return {"ok": False, "error": str(exc), "backends": backends.to_dict()}
        return _clean_sync_state(backends, slug, dry_run=effective_dry_run)

    verified = verify_manuscript_citations(
        project_root,
        manuscript=manuscript,
        bib=bib,
        manuscript_slug=manuscript_slug,
        zotero_mode=zotero_mode,
        obsidian_mode=obsidian_mode,
        obsidian_vault=obsidian_vault,
        zotero_client=zotero_client,
        enrichment=enrichment,
        write_local=False,
        cfg=cfg,
    )
    if not verified.get("ok"):
        return verified

    slug = verified["manuscript_slug"]
    if not target_cluster:
        target_cluster = validate_slug(f"ms-{slug}"[:64].strip("-_"), field="cluster")

    approve_all, approve_ids = _parse_approve_candidates(approve_candidates)
    candidates = verified["candidate_additions"]
    candidate_ids = {c["candidate_id"] for c in candidates}
    ref_ids = {ref["ref_id"] for ref in verified["references"]}
    if (len(candidate_ids) != len(candidates) or candidate_ids & ref_ids
            or any(cid != cid.strip() or not cid or cid.lower() == "all" or "," in cid
                   for cid in candidate_ids)):
        return {"ok": False, "error": "Use unique, unambiguous candidate IDs distinct from reference IDs."}
    if not approve_ids <= candidate_ids:
        return {"ok": False, "error": "Unknown candidate selection. Preview the current candidate IDs."}
    for cand in candidates:
        cand["approved"] = approve_all or cand["candidate_id"] in approve_ids

    quarantined_items: list[dict[str, Any]] = []
    warnings: list[str] = list(verified.get("warnings") or [])
    obs_actions: list[dict[str, Any]] = []
    zot_actions: list[dict[str, Any]] = []

    # Group occurrences by ref_id
    occs_by_ref: dict[str, list[dict[str, Any]]] = {}
    for occ in verified["occurrences"]:
        rid = occ.get("ref_id")
        if rid:
            occs_by_ref.setdefault(rid, []).append(occ)

    sync_items: list[dict[str, Any]] = []
    for ref in verified["references"]:
        rid = ref["ref_id"]
        occs = occs_by_ref.get(rid, [])
        if not occs:
            continue
        sync_items.append({
            "kind": "reference",
            "ref_id": rid,
            "title": ref.get("title") or "",
            "authors": list(ref.get("authors") or []),
            "year": ref.get("year") or "",
            "venue": ref.get("venue") or "",
            "doi": ref.get("doi") or "",
            "arxiv_id": ref.get("arxiv_id") or "",
            "url": ref.get("url") or "",
            "pdf_url": "",
            "zotero_item_key": ref.get("zotero_item_key") or "",
            "zotero_pdf_key": ref.get("zotero_pdf_key") or "",
            "zotero_matched": bool(ref.get("zotero_matched")),
            "obsidian_path": ref.get("obsidian_path") or "",
            "obsidian_slug": ref.get("obsidian_slug") or "",
            "obsidian_status": ref.get("obsidian_status") or "",
            "obsidian_matched": bool(ref.get("obsidian_matched")),
            "occurrences": occs,
        })

    for cand in candidates:
        cid = cand["candidate_id"]
        if not cand["approved"]:
            continue
        synthetic_occ = {
            "occurrence_id": f"cand-{cid}",
            "manuscript_section": cand.get("target_section") or "Proposed",
            "sentence": cand.get("target_claim") or cand.get("rationale") or "",
            "category": cand.get("category") or "background_framing",
            "cited_aspect": cand.get("cited_aspect") or cand.get("rationale") or "",
            "verdict": "unverified_no_fulltext",
            "evidence_quote": "",
            "pdf_page": None,
            "section_locator": cand.get("target_section") or "",
        }
        sync_items.append({
            "kind": "candidate",
            "ref_id": cid,
            "title": cand.get("title") or "",
            "authors": list(cand.get("authors") or []),
            "year": cand.get("year") or "",
            "venue": cand.get("venue") or "",
            "doi": cand.get("doi") or "",
            "arxiv_id": cand.get("arxiv_id") or "",
            "url": cand.get("url") or "",
            "pdf_url": cand.get("pdf_url") or "",
            "zotero_item_key": "",
            "zotero_pdf_key": "",
            "zotero_matched": False,
            "obsidian_path": "",
            "obsidian_slug": "",
            "obsidian_status": "",
            "obsidian_matched": False,
            "occurrences": [synthetic_occ],
        })

    # Re-check candidates against existing Zotero/Obsidian indexes if needed
    zot_adapter: _ZoteroAdapter | None = None
    zot_records: list[dict[str, Any]] = []
    if backends.zotero.available and backends.zotero.client is not None:
        zot_adapter = _ZoteroAdapter(backends.zotero.client)
        zot_records = _index_zotero_library(zot_adapter)

    obs_notes: list[dict[str, Any]] = []
    if backends.obsidian.available and backends.obsidian.vault_root is not None:
        obs_notes = _scan_obsidian_notes(backends.obsidian.vault_root)

    for item in sync_items:
        if item["kind"] == "candidate":
            if zot_records:
                zh = next((zr for zr in zot_records if _ref_matches_record(item, zr)), None)
                if zh:
                    item["zotero_matched"] = True
                    item["zotero_item_key"] = zh["key"]
                    item["zotero_pdf_key"] = zh["pdf_key"]
            if obs_notes:
                oh = next((on for on in obs_notes if _ref_matches_record(item, on)), None)
                if oh:
                    item["obsidian_matched"] = True
                    item["obsidian_path"] = str(oh["path"])
                    item["obsidian_slug"] = oh["slug"]
                    item["obsidian_status"] = oh["status"]

    # Quarantine any cited-not-in-references tokens (fail-closed: never create unreferenced items)
    seen_missing_keys: set[str] = set()
    for missing_occ in verified.get("cited_not_in_references") or []:
        mkey = missing_occ.get("cite_key") or missing_occ.get("raw_citation") or missing_occ.get("occurrence_id")
        if mkey in seen_missing_keys:
            continue
        seen_missing_keys.add(mkey)
        quarantined_items.append({
            "ref_id": str(mkey),
            "kind": "cited_not_in_references",
            "title": str(missing_occ.get("raw_citation") or ""),
            "doi": "",
            "arxiv_id": "",
            "reason": "missing_identifier: cited in manuscript but absent from references/bibliography",
        })

    # Fail-closed authenticity gate for items requiring creation in Zotero or Obsidian
    auth_cache: dict[str, tuple[bool, str]] = {}
    for item in sync_items:
        needs_zot_create = backends.zotero.available and backends.zotero.write_capable and not item["zotero_matched"]
        needs_obs_create = backends.obsidian.available and not item["obsidian_matched"]
        if needs_zot_create or needs_obs_create:
            ok_auth, auth_reason = _authenticity_check_for_creation(
                item,
                offline_trust_identifiers=offline_trust_identifiers,
                verify_identifier_fn=verify_identifier_fn,
            )
            auth_cache[item["ref_id"]] = (ok_auth, auth_reason)
            if not ok_auth:
                quarantined_items.append({
                    "ref_id": item["ref_id"],
                    "kind": item["kind"],
                    "title": item["title"],
                    "doi": item["doi"],
                    "arxiv_id": item["arxiv_id"],
                    "reason": auth_reason,
                })
        else:
            auth_cache[item["ref_id"]] = (True, "existing_matched")

    # --- Zotero Sync ---
    if backends.zotero.available and zot_adapter is not None:
        if not backends.zotero.write_capable:
            msg = "Zotero sync skipped: read-only client (missing ZOTERO_API_KEY / ZOTERO_LIBRARY_ID)."
            if not effective_dry_run and backends.zotero.mode == "require":
                return {"ok": False, "error": msg, "backends": backends.to_dict()}
            warnings.append(msg)
        else:
            existing_colls = zot_adapter.list_collections()
            ms_parent_key = _find_collection_ci(existing_colls, "Manuscripts", parent_key=False)
            if not ms_parent_key:
                zot_actions.append({"action": "create_collection", "name": "Manuscripts", "parent": None})
                if not effective_dry_run:
                    ms_parent_key = zot_adapter.create_collection("Manuscripts", parent_key=False)
            sub_coll_key = _find_collection_ci(existing_colls, slug, parent_key=ms_parent_key) if ms_parent_key else ""
            if not sub_coll_key:
                zot_actions.append({"action": "create_collection", "name": slug, "parent": ms_parent_key or "Manuscripts"})
                if not effective_dry_run and ms_parent_key:
                    sub_coll_key = zot_adapter.create_collection(slug, parent_key=ms_parent_key)

            zot_by_key = {zr["key"]: zr for zr in zot_records}
            attach_plans = []
            for item in sync_items:
                ok_auth, _ = auth_cache[item["ref_id"]]
                if not item["zotero_matched"] and not ok_auth:
                    continue
                item_key = item["zotero_item_key"]
                if not item["zotero_matched"]:
                    zot_actions.append({"action": "create_item", "ref_id": item["ref_id"], "title": item["title"], "doi": item["doi"]})
                    if not effective_dry_run:
                        tpl_type = "journalArticle"
                        pp_tmp = {"doi": item["doi"], "journal": item["venue"]}
                        apply_doi_prefix_overrides(pp_tmp)
                        if pp_tmp.get("item_type"):
                            tpl_type = pp_tmp["item_type"]
                        tpl = zot_adapter.get_template(tpl_type)
                        tpl["title"] = item["title"] or item["ref_id"]
                        tpl["DOI"] = item["doi"]
                        tpl["url"] = item["url"] or (f"https://arxiv.org/abs/{item['arxiv_id']}" if item["arxiv_id"] else "")
                        if item["year"]:
                            tpl["date"] = str(item["year"])
                        if pp_tmp.get("journal"):
                            if "publicationTitle" in tpl:
                                tpl["publicationTitle"] = pp_tmp["journal"]
                            elif "proceedingsTitle" in tpl:
                                tpl["proceedingsTitle"] = pp_tmp["journal"]
                        creators = []
                        for auth in item["authors"]:
                            if "," in auth:
                                last, first = [x.strip() for x in auth.split(",", 1)]
                                creators.append({"creatorType": "author", "firstName": first, "lastName": last})
                            else:
                                toks = auth.split()
                                creators.append({"creatorType": "author", "firstName": " ".join(toks[:-1]), "lastName": toks[-1] if toks else auth})
                        if creators:
                            tpl["creators"] = creators
                        if sub_coll_key:
                            tpl["collections"] = [sub_coll_key]
                        item_key = zot_adapter.create_item(tpl)
                        item["zotero_item_key"] = item_key
                        item["zotero_matched"] = True
                else:
                    existing_z = zot_by_key.get(item_key, {})
                    if sub_coll_key:
                        if sub_coll_key not in (existing_z.get("collections") or []):
                            zot_actions.append({"action": "add_to_collection", "item_key": item_key, "collection_key": sub_coll_key})
                            if not effective_dry_run:
                                zot_adapter.move_to_collection(item_key, sub_coll_key)
                    elif effective_dry_run:
                        zot_actions.append({
                            "action": "add_to_collection",
                            "item_key": item_key,
                            "collection_key": f"planned:Manuscripts/{slug}",
                        })

                if attach_pdfs and item_key and not item["zotero_pdf_key"]:
                    from research_hub.zotero.pdf_attach import PdfAttachPlan

                    attach_plans.append(
                        PdfAttachPlan(
                            item_key=item_key,
                            title=item["title"],
                            doi=item["doi"],
                            arxiv_id=item["arxiv_id"],
                            pdf_url=item.get("pdf_url") or "",
                            source="citation_sync",
                        )
                    )

                # Tags
                verdicts = [o.get("verdict") or "unverified_no_fulltext" for o in item["occurrences"]]
                primary_verdict = (
                    "contradicted" if "contradicted" in verdicts
                    else "nuance_needed" if "nuance_needed" in verdicts
                    else "supported" if "supported" in verdicts
                    else "unverified_no_fulltext"
                )
                cats = sorted({o.get("category") or "background_framing" for o in item["occurrences"]})
                desired_tags = [f"rh:ms:{slug}", f"rh:cite:{primary_verdict}"] + [f"rh:role:{c}" for c in cats]
                desired_set = set(desired_tags)
                existing_tags = set((zot_by_key.get(item_key, {}) or {}).get("tags") or [])
                other_ms_tags = [t for t in existing_tags if t.startswith("rh:ms:") and t != f"rh:ms:{slug}"]
                if not other_ms_tags:
                    stale_tags = sorted(
                        t
                        for t in existing_tags
                        if (t.startswith("rh:cite:") or t.startswith("rh:role:")) and t not in desired_set
                    )
                    if stale_tags and item_key:
                        zot_actions.append({"action": "remove_tags", "item_key": item_key, "tags": stale_tags})
                        if not effective_dry_run:
                            zot_adapter.remove_tags(item_key, stale_tags)
                missing_tags = [t for t in desired_tags if t not in existing_tags]
                if missing_tags:
                    zot_actions.append({"action": "add_tags", "item_key": item_key or item["ref_id"], "tags": missing_tags})
                    if not effective_dry_run and item_key:
                        zot_adapter.add_tags(item_key, missing_tags)

                # Owned replaceable child note
                note_html = _render_zotero_note_html(
                    slug,
                    item["occurrences"],
                    item_key=item_key,
                    pdf_key=item["zotero_pdf_key"],
                )
                owned_tag = _zotero_owned_note_tag(slug)
                owned_notes = []
                if item_key:
                    for child in zot_adapter.get_children(item_key):
                        cdata = child.get("data", child)
                        ctags = [t.get("tag") for t in (cdata.get("tags") or []) if isinstance(t, dict)]
                        if cdata.get("itemType") == "note" and owned_tag in ctags:
                            owned_notes.append(child)
                if not owned_notes:
                    zot_actions.append({"action": "create_owned_note", "item_key": item_key or item["ref_id"]})
                    if not effective_dry_run and item_key:
                        zot_adapter.create_note(item_key, note_html, [owned_tag])
                else:
                    first_note = owned_notes[0]
                    first_data = first_note.get("data", first_note)
                    existing_html = str(first_data.get("note") or "").strip()
                    if existing_html == note_html.strip() and len(owned_notes) == 1:
                        zot_actions.append({"action": "noop_note", "item_key": item_key})
                    else:
                        if existing_html != note_html.strip():
                            zot_actions.append({"action": "update_owned_note", "item_key": item_key})
                            if not effective_dry_run:
                                zot_adapter.update_note(first_note, note_html, [owned_tag])
                        for dup_note in owned_notes[1:]:
                            dkey = str((dup_note.get("data", dup_note)).get("key") or dup_note.get("key") or "")
                            if dkey:
                                zot_actions.append({"action": "trash_duplicate_owned_note", "item_key": item_key, "note_key": dkey})
                                if not effective_dry_run:
                                    zot_adapter.delete_item(dkey)

            if attach_pdfs and attach_plans:
                zot_actions.append({"action": "attach_pdfs", "count": len(attach_plans)})
                if not effective_dry_run:
                    from research_hub.zotero.pdf_attach import attach_pdfs as run_attach_pdfs

                    run_attach_pdfs(zot_adapter.raw_pyzotero(), attach_plans, cfg=cfg)

    # --- Obsidian Sync ---
    if backends.obsidian.available and backends.obsidian.vault_root is not None:
        vault_root = backends.obsidian.vault_root
        obs_by_path = {str(n["path"]): n for n in obs_notes}
        cited_note_paths: set[str] = set()
        used_slugs: set[str] = {n["slug"] for n in obs_notes}
        created_obs_hits: list[DedupHit] = []

        for item in sync_items:
            ok_auth, _ = auth_cache[item["ref_id"]]
            if not item["obsidian_matched"] and not ok_auth:
                continue
            usage_block = _render_obsidian_usage_block(
                slug,
                item["occurrences"],
                zotero_item_key=item["zotero_item_key"],
                zotero_pdf_key=item["zotero_pdf_key"],
            )
            if item["obsidian_matched"]:
                note_path = Path(item["obsidian_path"])
                cited_note_paths.add(str(note_path))
                orig_text = obs_by_path[str(note_path)]["text"]
                updated_text = orig_text
                cur_status = str(item.get("obsidian_status") or "").strip().lower()
                status_updated = False
                if cur_status in ("", "unread", "reading"):
                    updated_text = _update_frontmatter_fields(updated_text, {"status": "cited"})
                    status_updated = True
                updated_text, block_changed = _upsert_managed_block(updated_text, slug, usage_block)
                if updated_text != orig_text:
                    obs_actions.append({
                        "action": "update_note",
                        "path": str(note_path),
                        "status_to_cited": status_updated,
                        "block_changed": block_changed,
                    })
                    if not effective_dry_run:
                        safe_note = safe_join(vault_root, *note_path.relative_to(vault_root).parts, reject_symlinks=True)
                        atomic_write_text(safe_note, updated_text)
                else:
                    obs_actions.append({"action": "noop_note", "path": str(note_path)})
            else:
                first_auth = item["authors"][0] if item["authors"] else ""
                note_slug = make_paper_slug(first_auth, item["year"], item["title"] or item["ref_id"])
                note_slug = _slugify_stem(note_slug)
                base_slug = note_slug
                suffix_n = 2
                while note_slug in used_slugs:
                    note_slug = _slugify_stem(f"{base_slug}-{suffix_n}")
                    suffix_n += 1
                used_slugs.add(note_slug)
                item["obsidian_slug"] = note_slug
                dest_path = safe_join(vault_root, "raw", target_cluster, f"{note_slug}.md", reject_symlinks=True)
                cited_note_paths.add(str(dest_path))
                obs_actions.append({"action": "create_note", "path": str(dest_path), "cluster": target_cluster})
                if not effective_dry_run:
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    new_md = _render_new_paper_note(
                        item,
                        cluster_slug=target_cluster,
                        zotero_key=item["zotero_item_key"],
                        usage_block=usage_block,
                    )
                    atomic_write_text(dest_path, new_md)
                    created_obs_hits.append(
                        DedupHit(
                            source="obsidian",
                            doi=normalize_doi(str(item.get("doi") or "")),
                            title=str(item.get("title") or ""),
                            zotero_key=item.get("zotero_item_key") or None,
                            obsidian_path=str(dest_path),
                        )
                    )

        if not effective_dry_run and created_obs_hits:
            rh_dir = vault_root / ".research_hub"
            dedup_path = rh_dir / "dedup_index.json"
            if (rh_dir.is_dir() and not _is_linked_node(rh_dir)) or dedup_path.is_file():
                safe_dedup = safe_join(vault_root, ".research_hub", "dedup_index.json", reject_symlinks=True)
                dedup_idx = DedupIndex.load(safe_dedup)
                for hit in created_obs_hits:
                    dedup_idx.add(hit)
                dedup_idx.save(safe_dedup)

        # Strip stale managed blocks on notes no longer cited by this manuscript
        for note in obs_notes:
            npath_str = str(note["path"])
            if npath_str in cited_note_paths:
                continue
            stripped_text, changed = _strip_managed_block(note["text"], slug)
            if changed:
                obs_actions.append({"action": "strip_stale_block", "path": npath_str})
                if not effective_dry_run:
                    safe_note = safe_join(vault_root, *note["path"].relative_to(vault_root).parts, reject_symlinks=True)
                    atomic_write_text(safe_note, stripped_text)

        # Write 00_citation_map.md and citations.base
        map_entries: list[dict[str, Any]] = []
        for item in sync_items:
            ok_auth, _ = auth_cache[item["ref_id"]]
            if not item["obsidian_matched"] and not ok_auth:
                continue
            for occ in item["occurrences"]:
                map_entries.append({
                    "ref_id": item["ref_id"],
                    "title": item["title"],
                    "obsidian_slug": item["obsidian_slug"],
                    "manuscript_section": occ.get("manuscript_section") or "",
                    "category": occ.get("category") or "background_framing",
                    "cited_aspect": occ.get("cited_aspect") or "",
                    "verdict": occ.get("verdict") or "unverified_no_fulltext",
                    "evidence_quote": occ.get("evidence_quote") or "",
                    "pdf_page": occ.get("pdf_page"),
                    "section_locator": occ.get("section_locator") or "",
                    "zotero_item_key": item["zotero_item_key"],
                    "zotero_pdf_key": item["zotero_pdf_key"],
                })
        map_path = safe_join(vault_root, "manuscripts", slug, "00_citation_map.md", reject_symlinks=True)
        base_path = safe_join(vault_root, "manuscripts", slug, "citations.base", reject_symlinks=True)
        obs_actions.append({"action": "write_citation_map", "path": str(map_path)})
        obs_actions.append({"action": "write_citations_base", "path": str(base_path)})
        if not effective_dry_run:
            map_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(map_path, _render_citation_map_md(slug, map_entries))
            atomic_write_text(base_path, _build_citations_base_yaml(slug))

    return {
        "ok": True,
        "dry_run": effective_dry_run,
        "clean": False,
        "manuscript_slug": slug,
        "manuscript_path": verified["manuscript_path"],
        "backends": backends.to_dict(),
        "zotero_backup_reminder": ZOTERO_BACKUP_REMINDER if backends.zotero.available else "",
        "obsidian_actions": obs_actions,
        "zotero_actions": zot_actions,
        "quarantined_items": quarantined_items,
        "warnings": warnings,
        "candidate_additions": [
            {key: cand[key] for key in ("candidate_id", "title", "doi", "arxiv_id",
                                        "target_section", "category", "cited_aspect", "approved")}
            for cand in candidates
        ],
        "summary": {
            "candidates_selected": sum(c["approved"] for c in candidates),
            "items_considered": len(sync_items),
            "quarantined_count": len(quarantined_items),
            "obsidian_action_count": len(obs_actions),
            "zotero_action_count": len(zot_actions),
        },
    }


# ---------------------------------------------------------------------------
# CLI Handlers & Entrypoints
# ---------------------------------------------------------------------------

def _resolve_cli_project_root(args: argparse.Namespace, cfg: Any) -> Path:
    del cfg
    explicit = getattr(args, "project", None) or getattr(args, "vault", None)
    if explicit:
        return Path(explicit).expanduser()
    return Path.cwd()


def citation_review_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Project an audit onto counts and one actionable issue, without private strings."""
    if not report.get("ok"):
        hints = {
            "manuscript": "Choose a readable manuscript using a project-relative or absolute path.",
            "bib": "Check the bibliography file using a project-relative or absolute path.",
            "enrichment": "Check the enrichment JSON or YAML and its project-relative or absolute path.",
        }
        if report.get("error_input") in hints:
            return {"ok": False, "error": hints[report["error_input"]]}
        return {"ok": False, "error": "Citation audit failed. Check inputs and backend settings locally."}

    occurrences = report["occurrences"]
    summary = report["summary"]
    first = None
    # A late contradiction takes priority over repeated warnings in earlier sections.
    priorities = [
        ("Review the contradictory assessment against the original source.",
         lambda o: o["verdict"] == "contradicted"),
        ("Resolve the missing or ambiguous reference.",
         lambda o: not o.get("ref_id")),
        ("Compare the disputed quote with the cited version.",
         lambda o: o["quote_verified"] is False),
        ("Review whether the claim needs qualification.",
         lambda o: o["verdict"] == "nuance_needed"),
        ("Read the cited passage before relying on this claim.",
         lambda o: o["verdict"] == "unverified_no_fulltext"),
    ]
    for action, matches in priorities:
        first = next((o["occurrence_id"] for o in occurrences if matches(o)), None)
        if first:
            break
    else:
        if not occurrences:
            action = "No citations detected. Check the document and citation format."
        elif summary["uncited_references"]:
            action = "Review the uncited bibliography entries."
        elif report["warnings"]:
            action = "Inspect the audit warnings before using the results."
        else:
            action = "Confirm that the original passages support the claims in context."

    return {
        "ok": True,
        "summary": summary,
        "next_action": action,
        "first_occurrence": first,
        "warning_count": len(report["warnings"]),
        "backends": {k: report["backends"][k]["available"] for k in ("zotero", "obsidian")},
        "written_file_count": len(report["written_files"]),
    }


def _format_verify_human(report: dict[str, Any]) -> str:
    if not report.get("ok"):
        return f"[verify-citations] ERROR: {report.get('error', 'unknown error')}"
    review = citation_review_summary(report)
    s = report["summary"]
    first = review["first_occurrence"]
    target = f" [{first}]" if first else ""
    lines = [
        f"[verify-citations]{target} {review['next_action']}",
        f"  {s['total_occurrences']} citations | {s['contradicted']} contradicted | "
        f"{s['nuance_needed']} need qualification | {s['unverified_no_fulltext']} unverified | "
        f"{s['supported']} assessed as supported",
        f"  {s['quote_matches']} local quote matches | {s['quote_warnings']} unchecked or differing quotes | "
        f"{s['cited_not_in_references']} unresolved references | {s['uncited_references']} uncited",
        f"  {review['warning_count']} warnings. Use --json for details.",
    ]
    if report["written_files"]:
        lines.append(f"  Audit: {report['written_files'][1]}")
    return "\n".join(lines)


def _format_sync_human(report: dict[str, Any]) -> str:
    if not report.get("ok"):
        return f"[sync-citations] ERROR: {report.get('error', 'unknown error')}"
    mode_lbl = "DRY-RUN" if report.get("dry_run") else "APPLIED"
    lines = [f"[sync-citations] {mode_lbl} slug={report['manuscript_slug']}"]
    if candidates := report.get("candidate_additions"):
        selected = report["summary"]["candidates_selected"]
        lines.append(f"  Candidates selected: {selected}/{len(candidates)}. Review IDs with --json.")
    if report.get("zotero_backup_reminder"):
        lines.append(f"  Reminder: {report['zotero_backup_reminder']}")
    lines.append(
        f"  Actions: obsidian={len(report.get('obsidian_actions') or [])}, "
        f"zotero={len(report.get('zotero_actions') or [])}, "
        f"quarantined={len(report.get('quarantined_items') or [])}"
    )
    for w in report.get("warnings") or []:
        lines.append(f"  [WARN] {w}")
    return "\n".join(lines)


def context_verify_citations(args: argparse.Namespace, cfg: Any) -> int:
    """CLI handler for `research-hub context verify-citations`."""
    root = _resolve_cli_project_root(args, cfg)
    report = verify_manuscript_citations(
        root,
        manuscript=getattr(args, "manuscript", None),
        bib=getattr(args, "bib", None),
        manuscript_slug=getattr(args, "manuscript_slug", None),
        zotero_mode=getattr(args, "zotero", "auto") or "auto",
        obsidian_mode=getattr(args, "obsidian", "auto") or "auto",
        obsidian_vault=getattr(args, "obsidian_vault", None),
        verify_online=bool(getattr(args, "verify_online", False)),
        enrichment=getattr(args, "enrich_from", None),
        write_local=bool(getattr(args, "write_local", False)),
        inputs_only=bool(getattr(args, "inputs_only", False)),
        cfg=cfg,
    )
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(_format_verify_human(report))
    return 0 if report.get("ok") else 1


def context_sync_citations(args: argparse.Namespace, cfg: Any) -> int:
    """CLI handler for `research-hub context sync-citations`."""
    root = _resolve_cli_project_root(args, cfg)
    dry_run_flag = bool(getattr(args, "dry_run", False))
    apply_flag = bool(getattr(args, "apply", False))
    effective_dry_run = True if dry_run_flag else (not apply_flag)
    report = sync_manuscript_citations(
        root,
        manuscript=getattr(args, "manuscript", None),
        bib=getattr(args, "bib", None),
        manuscript_slug=getattr(args, "manuscript_slug", None),
        zotero_mode=getattr(args, "zotero", "auto") or "auto",
        obsidian_mode=getattr(args, "obsidian", "auto") or "auto",
        obsidian_vault=getattr(args, "obsidian_vault", None),
        enrichment=getattr(args, "enrich_from", None),
        cluster=getattr(args, "cluster", None),
        approve_candidates=getattr(args, "approve_candidates", None),
        attach_pdfs=bool(getattr(args, "attach_pdfs", False)),
        offline_trust_identifiers=bool(getattr(args, "offline_trust_identifiers", False)),
        apply=apply_flag and not dry_run_flag,
        dry_run=effective_dry_run,
        clean=bool(getattr(args, "clean", False)),
        cfg=cfg,
    )
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(_format_sync_human(report))
    return 0 if report.get("ok") else 1


def add_citation_cli_arguments(parser: argparse.ArgumentParser, *, is_sync: bool) -> None:
    """Register shared citation verifier / sync arguments on an argparse parser."""
    parser.add_argument("--project", "--vault", dest="project", default=None, help="Project root (default: current working directory)")
    parser.add_argument("--manuscript", default=None, help="Manuscript file, project-relative or absolute (.md/.txt/.tex/.docx)")
    parser.add_argument("--bib", default=None, help="Companion .bib file, project-relative or absolute")
    parser.add_argument("--manuscript-slug", default=None, help="Explicit manuscript slug")
    parser.add_argument("--zotero", choices=["auto", "off", "require"], default="auto", help="Zotero backend mode")
    parser.add_argument("--obsidian", choices=["auto", "off", "require"], default="auto", help="Obsidian backend mode")
    parser.add_argument("--obsidian-vault", default=None, help="Explicit Obsidian vault root")
    parser.add_argument("--enrich-from", default=None, help="Agent enrichment JSON/YAML file, project-relative or absolute")
    if not is_sync:
        parser.add_argument("--inputs-only", action="store_true", help=(
            "Read only --manuscript and explicitly supplied --bib or --enrich-from inputs. "
            "Skip automatic bibliographies, project sources, connectors and online checks."
        ))
        parser.add_argument("--verify-online", action="store_true", help="Verify identifiers/titles online")
        parser.add_argument("--write-local", action="store_true", help="Write .paper/citation_audit.* and .bib")
    else:
        parser.add_argument("--cluster", default=None, help="Target Obsidian cluster for new paper notes")
        parser.add_argument("--approve-candidates", default=None, help="Candidate IDs to approve (comma-separated or 'all')")
        parser.add_argument("--attach-pdfs", action="store_true", help="Attach open-access PDFs to Zotero items")
        parser.add_argument("--offline-trust-identifiers", action="store_true", help="Trust DOI/arXiv IDs without HTTP check")
        parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing (default)")
        parser.add_argument("--apply", action="store_true", help="Apply Obsidian/Zotero sync changes")
        parser.add_argument("--clean", action="store_true", help="Remove managed blocks/notes/tags for this manuscript")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")


def cli_verify_citations(argv: list[str] | None = None) -> int:
    """Standalone CLI entrypoint `research-hub-verify-citations`."""
    parser = argparse.ArgumentParser(
        prog="research-hub-verify-citations",
        description="Extract and verify manuscript citations against Zotero, Obsidian, and local sources.",
    )
    add_citation_cli_arguments(parser, is_sync=False)
    args = parser.parse_args(argv)
    return context_verify_citations(args, None)


def cli_sync_citations(argv: list[str] | None = None) -> int:
    """Standalone CLI entrypoint `research-hub-sync-citations`."""
    parser = argparse.ArgumentParser(
        prog="research-hub-sync-citations",
        description="Sync verified manuscript citations to Obsidian and Zotero (dry-run by default).",
    )
    add_citation_cli_arguments(parser, is_sync=True)
    args = parser.parse_args(argv)
    return context_sync_citations(args, None)
