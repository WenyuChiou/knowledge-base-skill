"""MCP stdio server exposing research-hub tools to AI assistants.

Start with:
    research-hub serve
    # or
    python -m research_hub.mcp_server

Claude Desktop config (~/.claude/claude_desktop_config.json):
    {
      "mcpServers": {
        "research-hub": {
          "command": "research-hub",
          "args": ["serve"]
        }
      }
    }
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, Callable, Literal

from research_hub import __version__
from research_hub._deprecation import warn_deprecated
from research_hub.config import get_config, require_config
from research_hub.security import ValidationError, validate_identifier, validate_slug

try:
    from fastmcp import FastMCP
except ImportError:  # pragma: no cover - dependency is optional
    FastMCP = None


class _FallbackToolManager:
    def __init__(self) -> None:
        self._tools: dict[str, Callable[..., Any]] = {}
        self._annotations: dict[str, dict[str, Any] | None] = {}


class _FallbackMCP:
    def __init__(self, name: str, instructions: str = "", *, version: str | None = None) -> None:
        self.name = name
        self.version = version
        self.instructions = instructions
        self._tool_manager = _FallbackToolManager()

    def tool(
        self,
        name_or_fn: str | Callable[..., Any] | None = None,
        *,
        name: str | None = None,
        annotations: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> Any:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            resolved = name or (name_or_fn if isinstance(name_or_fn, str) else None) or func.__name__
            self._tool_manager._tools[resolved] = func
            self._tool_manager._annotations[resolved] = annotations
            setattr(func, "_mcp_annotations", annotations)
            return func

        if callable(name_or_fn):
            return decorator(name_or_fn)
        return decorator

    def run(self) -> None:
        raise RuntimeError("fastmcp is not installed")


_MCP_CLS = FastMCP if FastMCP is not None else _FallbackMCP

mcp = _MCP_CLS(
    "research-hub",
    version=__version__,
    instructions=(
        "Academic literature pipeline and local research workstation. Search papers, "
        "verify DOIs, curate/screen sources, inspect blind spots and flow metrics, "
        "and export citations under explicit human approval boundaries."
    ),
)


def _ann(
    *,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
) -> dict[str, bool]:
    return {
        "readOnlyHint": read_only,
        "destructiveHint": destructive,
        "idempotentHint": idempotent,
        "openWorldHint": open_world,
    }


_READ_ONLY_LOCAL = _ann(read_only=True, idempotent=True)
_READ_ONLY_OPEN = _ann(read_only=True, idempotent=True, open_world=True)
_WRITE_ADDITIVE = _ann()
_WRITE_IDEMPOTENT = _ann(idempotent=True)
_WRITE_IDEMPOTENT_OPEN = _ann(idempotent=True, open_world=True)
_WRITE_DESTRUCTIVE = _ann(destructive=True)
_WRITE_OPEN_WORLD = _ann(open_world=True)

_MCP_TOOL_ANNOTATIONS: dict[str, dict[str, bool]] = {
    **{
        nm: _READ_ONLY_LOCAL
        for nm in (
            "workspace_inspect",
            "list_clusters",
            "show_cluster",
            "list_quotes",
            "build_citation",
            "export_citation",
            "search_vault",
            "run_doctor",
            "get_config_info",
            "get_topic_digest",
            "read_topic_overview",
            "list_topic_notes",
            "propose_subtopics",
            "emit_assignment_prompt",
            "fit_check_prompt",
            "fit_check_audit",
            "fit_check_drift",
            "autofill_emit",
            "list_crystals",
            "read_crystal",
            "emit_crystal_prompt",
            "check_crystal_staleness",
            "read_cluster_memory",
            "cluster_prisma",
            "list_papers_by_label",
            "discover_status",
            "examples_list",
            "examples_show",
            "suggest_cluster_split",
            "propose_research_setup",
            "sync_cluster",
            "plan_research_workflow",
            "workflow_status",
            "workflow_validate",
            "list_quarantine",
            "show_quarantine",
            # Deprecated gated aliases (read-only)
            "list_orphan_papers",
            "summarize_rebind_status",
            "list_entities",
            "list_claims",
            "list_methods",
            "read_briefing",
        )
    },
    **{
        nm: _READ_ONLY_OPEN
        for nm in (
            "web_search",
            "search_papers",
            "enrich_candidates",
            "verify_paper",
            "source_validate",
            "suggest_integration",
            "get_references",
            "get_citations",
        )
    },
    "verify_manuscript_citations": _WRITE_IDEMPOTENT_OPEN,
    **{
        nm: _WRITE_IDEMPOTENT
        for nm in (
            "write_topic_overview",
            "emit_cluster_base",
            "generate_dashboard",
            "label_paper",
            "mark_paper",
            "examples_copy",
            "notebooklm_bundle",
        )
    },
    **{
        nm: _WRITE_ADDITIVE
        for nm in (
            "capture_quote",
            "apply_subtopic_assignments",
            "build_topic_notes",
            "fit_check_apply",
            "autofill_apply",
            "apply_crystals",
            "apply_cluster_summaries",
            "apply_fit_check_to_labels",
            "workflow_initialize",
            "workflow_decide",
            "workflow_resume",
            "discover_new",
            "discover_variants",
            "discover_continue",
            "restore_quarantine",
            "workspace_manuscript",
            "workspace_task",
            "workspace_action",
        )
    },
    **{
        nm: _WRITE_DESTRUCTIVE
        for nm in (
            "workspace_project",
            "workspace_hygiene",
            "remove_paper",
            "move_paper",
            "merge_clusters",
            "split_cluster",
            "prune_cluster",
            "cleanup_garbage",
            "tidy_vault",
            "discover_clean",
            "cluster_rebind",
            "compose_draft",
            "compose_brief_draft",
            "workflow_migrate",
            "propose_cluster_rebind",
            "apply_cluster_rebind",
        )
    },
    **{
        nm: _WRITE_OPEN_WORLD
        for nm in (
            "add_paper",
            "import_folder_tool",
            "collect_to_cluster",
            "summarize_cluster",
            "auto_research_topic",
            "source_fetch",
            "ask_cluster",
            "ask_cluster_notebooklm",
            "brief_cluster",
            "notebooklm_upload",
            "notebooklm_generate",
            "notebooklm_download",
            "download_artifacts",
            "sync_manuscript_citations",
        )
    },
}

_orig_mcp_tool = mcp.tool


def _annotated_mcp_tool(
    name_or_fn: str | Callable[..., Any] | None = None,
    *args: Any,
    annotations: dict[str, Any] | None = None,
    **kwargs: Any,
) -> Any:
    if callable(name_or_fn):
        ann = annotations if annotations is not None else _MCP_TOOL_ANNOTATIONS.get(name_or_fn.__name__)
        return _orig_mcp_tool(annotations=ann, **kwargs)(name_or_fn)

    explicit_name = kwargs.get("name") or (name_or_fn if isinstance(name_or_fn, str) else None)

    def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        tool_name = explicit_name or fn.__name__
        ann = annotations if annotations is not None else _MCP_TOOL_ANNOTATIONS.get(tool_name)
        call_kwargs = dict(kwargs)
        call_kwargs["annotations"] = ann
        if name_or_fn is not None:
            return _orig_mcp_tool(name_or_fn, *args, **call_kwargs)(fn)
        return _orig_mcp_tool(*args, **call_kwargs)(fn)

    return _decorator


mcp.tool = _annotated_mcp_tool  # type: ignore[method-assign]


def _tool_error(exc: Exception) -> dict[str, str]:
    return {"error": str(exc)}


def _warn_mcp_deprecated_alias(tool_name: str, replacement: str) -> None:
    warn_deprecated(
        f"MCP tool {tool_name}",
        replacement=replacement,
        removed_in="v2.0.0",
        stacklevel=3,
    )


# Whether deprecated MCP tool aliases should be registered on the FastMCP
# instance. Default OFF — the aliases are still defined as Python functions
# (so internal callers and `from research_hub.mcp_server import X` keep
# working), but they are NOT advertised in the MCP tool list. This keeps
# the LLM-facing tool surface lean for disambiguation, which Glama's Tool
# Definition Quality Score (TDQS) rewards. The aliases are scheduled for
# full removal in v2.0.0 anyway; this gates them between v1.0 and v2.0
# without breaking SemVer.
#
# To restore legacy behavior (re-expose the 10 deprecated aliases to MCP
# clients), set: RESEARCH_HUB_MCP_INCLUDE_DEPRECATED=1
#
# The 10 affected aliases and their canonical replacements:
#   propose_cluster_rebind   → cluster_rebind(action='propose')
#   apply_cluster_rebind     → cluster_rebind(action='apply')
#   list_orphan_papers       → cluster_rebind(action='list_orphans')
#   summarize_rebind_status  → cluster_rebind(action='status')
#   list_entities            → read_cluster_memory(kind='entities')
#   list_claims              → read_cluster_memory(kind='claims')
#   list_methods             → read_cluster_memory(kind='methods')
#   read_briefing            → ask_cluster(source='notebooklm', mode='briefing')
#   ask_cluster_notebooklm   → ask_cluster(source='notebooklm')
#   brief_cluster            → ask_cluster(source='notebooklm', mode='brief')
_INCLUDE_DEPRECATED_MCP_TOOLS: bool = (
    os.environ.get("RESEARCH_HUB_MCP_INCLUDE_DEPRECATED", "").strip().lower()
    in ("1", "true", "yes", "on")
)


def _deprecated_mcp_tool() -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Conditionally register a deprecated alias as an MCP tool.

    Returns ``mcp.tool()`` when ``RESEARCH_HUB_MCP_INCLUDE_DEPRECATED=1`` is
    set in the environment (legacy compatibility mode), otherwise returns a
    no-op decorator that leaves the function defined but unregistered.
    """
    if _INCLUDE_DEPRECATED_MCP_TOOLS:
        return mcp.tool()

    def _noop(fn: Callable[..., Any]) -> Callable[..., Any]:
        return fn

    return _noop


def _entrypoint_tool_error(exc: Exception, cluster_slug: str | None = None) -> dict[str, object]:
    if isinstance(exc, FileNotFoundError):
        return {
            "ok": False,
            "error": "vault not initialized",
            "hint": "Run: research-hub init",
            "details": str(exc),
        }
    if isinstance(exc, KeyError):
        cluster_name = cluster_slug or str(exc).strip("'")
        return {
            "ok": False,
            "error": f"cluster not found: {cluster_name}",
            "hint": f"Run: research-hub clusters new --query '{cluster_name}'",
        }
    return {
        "ok": False,
        "error": str(exc),
        "hint": "Check vault state with: research-hub doctor",
    }


# v1.1 P2-5e — the typed MCP path-param validation contract. Every tool
# parameter whose NAME looks like a slug / cluster path segment (see
# ``_looks_like_slug_param``) MUST appear in one of these sets, so that
# ``_validate_mcp_args`` validates it and a hostile value (``../``, separators,
# nulls) can never reach ``safe_join`` unchecked. Completeness against the LIVE
# tool registry is proven by ``tests/test_v110_mcp_path_param_contract.py``;
# the validator below ALSO fails closed, so a call site that passes an
# unregistered slug-like kwarg raises instead of silently passing it through.
_IDENTIFIER_PARAM_NAMES = frozenset({"identifier", "doi_or_slug"})
_SLUG_PARAM_NAMES = frozenset(
    {
        "cluster",
        "cluster_slug",
        "slug",
        "crystal_slug",
        "manuscript_slug",
        "to_cluster",
        "source",
        "into",
    }
)
_VALIDATED_PARAM_NAMES = _SLUG_PARAM_NAMES | _IDENTIFIER_PARAM_NAMES


def _looks_like_slug_param(name: str) -> bool:
    """Naming convention for a param that denotes a slug / cluster path segment.

    Conservative — only names that strongly imply a filesystem-path slug, so a
    new tool param like ``dest_slug`` / ``target_cluster`` is caught while a
    plain ``query`` / ``kind`` is not. Any name flagged here MUST be in
    ``_VALIDATED_PARAM_NAMES`` (enforced fail-closed below + by the meta-test).
    """
    return (
        name == "slug"
        or name == "cluster"
        or name == "source"   # cluster-merge source slug
        or name == "into"     # cluster-merge target slug
        or name.endswith("_slug")
        or name.endswith("_cluster")
    )


def _validate_mcp_args(**kwargs: object) -> dict[str, object]:
    validated: dict[str, object] = {}
    for field, value in kwargs.items():
        if value is None:
            validated[field] = None
        elif field in _IDENTIFIER_PARAM_NAMES:
            validated[field] = validate_identifier(value, field=field)
        elif field in _SLUG_PARAM_NAMES:
            validated[field] = validate_slug(value, field=field)
        elif _looks_like_slug_param(field):
            # Fail closed: a slug-like param reached the validator without being
            # registered. This is a programming error (a tool added a path param
            # but forgot the contract) — refuse rather than pass an unvalidated
            # path segment downstream to safe_join.
            raise ValidationError(
                f"path-like MCP param {field!r} is not in the validation contract; "
                "add it to _SLUG_PARAM_NAMES / _IDENTIFIER_PARAM_NAMES in mcp_server.py"
            )
        else:
            validated[field] = value
    return validated


def search_papers(
    query: str,
    limit: int = 10,
    verify: bool = False,
    year_from: int | None = None,
    year_to: int | None = None,
    min_citations: int = 0,
    backends: list[str] | None = None,
    exclude_types: list[str] | None = None,
    exclude_terms: list[str] | None = None,
    min_confidence: float = 0.0,
    rank_by: str = "smart",
    field: str | None = None,
    region: str | None = None,
) -> list[dict[str, Any]] | dict[str, str]:
    """Search for academic papers across multiple backends."""
    try:
        from research_hub.config import get_config
        from research_hub.dedup import DedupIndex, normalize_doi
        from research_hub.search import search_papers as _search_papers
        from research_hub.search.fallback import (
            DEFAULT_BACKENDS,
            resolve_backends_for_field,
            resolve_backends_for_region,
        )

        cfg = get_config()
        index_path = cfg.research_hub_dir / "dedup_index.json"
        index = DedupIndex.load(index_path) if index_path.exists() else DedupIndex()

        if region:
            backend_list = resolve_backends_for_region(region)
        elif field:
            backend_list = resolve_backends_for_field(field)
        elif backends:
            backend_list = tuple(backends)
        else:
            backend_list = DEFAULT_BACKENDS
        results = _search_papers(
            query,
            limit=min(limit, 100),
            year_from=year_from,
            year_to=year_to,
            min_citations=min_citations,
            backends=backend_list,
            exclude_types=tuple(exclude_types or []),
            exclude_terms=tuple(exclude_terms or []),
            min_confidence=min_confidence,
            rank_by=rank_by,
        )
        ingested = {normalize_doi(doi) for doi in index.doi_to_hits.keys() if doi}

        output: list[dict[str, Any]] = []
        for result in results:
            already = normalize_doi(result.doi) in ingested
            entry: dict[str, Any] = {
                "title": result.title,
                "doi": result.doi,
                "arxiv_id": result.arxiv_id,
                "authors": result.authors,
                "year": result.year,
                "metadata_year": result.metadata_year,
                "venue": result.venue,
                "citation_count": result.citation_count,
                "url": result.url,
                "pdf_url": result.pdf_url,
                "abstract": result.abstract,
                "abstract_source": result.abstract_source,
                "source": result.source,
                "confidence": result.confidence,
                "found_in": result.found_in,
                "doc_type": result.doc_type,
                "already_in_vault": already,
            }
            if verify and result.doi:
                from research_hub.verify import verify_doi

                verified = verify_doi(result.doi)
                entry["verified"] = verified.ok
                entry["verification_reason"] = verified.reason
            output.append(entry)
        return output
    except Exception as exc:  # pragma: no cover - exercised via failure tests
        return _tool_error(exc)


@mcp.tool()
def web_search(query: str, max_results: int = 10, provider: str = "auto") -> dict[str, Any]:
    """General web search (blog posts / docs / news / GitHub READMEs).

    Use alongside auto_research_topic when the user's need extends beyond
    peer-reviewed papers and into official docs, engineering blogs, or news.
    """
    try:
        from research_hub.search.websearch import WebSearchBackend, _select_provider

        selected = _select_provider(None if provider == "auto" else provider)
        backend = WebSearchBackend(provider=None if provider == "auto" else provider)
        results = backend.search(query, limit=max_results)
        return {
            "ok": True,
            "provider": selected.name,
            "results": [
                {
                    "title": result.title,
                    "url": result.url,
                    "abstract": result.abstract,
                    "abstract_source": result.abstract_source,
                    "venue": result.venue,
                    "doc_type": result.doc_type,
                    "year": result.year,
                }
                for result in results
            ],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "provider": provider, "results": []}


def enrich_candidates(
    candidates: list[str],
    backends: list[str] | None = None,
) -> list[dict[str, Any]] | dict[str, str]:
    """Resolve candidate identifiers to full paper records."""
    try:
        from research_hub.search import enrich_candidates as _enrich

        backend_list = tuple(backends) if backends else ("openalex", "arxiv", "semantic-scholar")
        resolved = _enrich(candidates, backends=backend_list)
        return [asdict(r) for r in resolved if r is not None]
    except Exception as exc:
        return _tool_error(exc)


def verify_paper(
    doi: str | None = None,
    arxiv_id: str | None = None,
    title: str | None = None,
    authors: list[str] | None = None,
    year: int | None = None,
) -> dict[str, Any]:
    """Verify a paper exists via DOI, arXiv ID, or fuzzy title match."""
    try:
        from research_hub.config import get_config
        from research_hub.verify import VerifyCache, verify_arxiv, verify_doi, verify_paper as verify_title

        cfg = get_config()
        cache = VerifyCache(cfg.research_hub_dir / "verify_cache.json")

        if doi:
            result = verify_doi(doi, cache=cache)
        elif arxiv_id:
            result = verify_arxiv(arxiv_id, cache=cache)
        elif title:
            result = verify_title(title, authors=authors or [], year=year, cache=cache)
        else:
            return {"ok": False, "reason": "Provide at least one of: doi, arxiv_id, title"}

        return asdict(result)
    except Exception as exc:  # pragma: no cover - exercised via failure tests
        return _tool_error(exc)


def source_fetch(
    output_dir: str,
    doi: str = "",
    url: str = "",
    title: str = "",
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Fetch credential-free public source evidence into a new directory."""
    try:
        from research_hub.source_fetch import fetch_public_source

        result = fetch_public_source(
            output_dir=Path(output_dir),
            doi=doi,
            url=url,
            title=title,
            timeout=timeout,
        ).to_dict()
        if result["status"] != "available":
            return {
                "ok": False,
                "error": "source fetch did not produce an available result",
                "status": result["status"],
                "result": result,
            }
        return {"ok": True, "result": result}
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
        }


def source_validate(
    result_path: str,
    output_dir: str | None = None,
) -> dict[str, Any]:
    """Replay a saved public-source result from its exact raw response bytes."""
    try:
        from research_hub.source_fetch import validate_source_fetch

        report = validate_source_fetch(
            Path(result_path),
            output_dir=Path(output_dir) if output_dir else None,
        )
        if report.get("valid") is not True:
            return {
                "ok": False,
                "error": "source validation failed",
                "errors": report.get("errors", []),
                "report": report,
            }
        return {"ok": True, "report": report}
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
        }


def suggest_integration(
    identifier: str,
    top_clusters: int = 3,
    top_related: int = 5,
) -> dict[str, Any]:
    """Suggest which cluster a paper belongs to and find related papers."""
    try:
        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config
        from research_hub.dedup import DedupIndex
        from research_hub.search import SemanticScholarClient
        from research_hub.suggest import (
            PaperInput,
            suggest_cluster_for_paper,
            suggest_related_papers,
        )

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        index = DedupIndex.load(cfg.research_hub_dir / "dedup_index.json")

        paper = None
        if re.match(r"10\.\d{4,}", identifier):
            fetched = SemanticScholarClient().get_paper(identifier)
            if fetched is not None:
                paper = PaperInput(
                    title=fetched.title,
                    doi=fetched.doi,
                    authors=fetched.authors,
                    year=fetched.year,
                    venue=fetched.venue,
                    abstract=fetched.abstract,
                )
        elif re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", identifier):
            fetched = SemanticScholarClient().get_paper(f"ArXiv:{identifier}")
            if fetched is not None:
                paper = PaperInput(
                    title=fetched.title,
                    doi=fetched.doi,
                    authors=fetched.authors,
                    year=fetched.year,
                    venue=fetched.venue,
                    abstract=fetched.abstract,
                )

        if paper is None:
            paper = PaperInput(title=identifier)

        clusters = suggest_cluster_for_paper(paper, registry, index, top_n=top_clusters)
        related = suggest_related_papers(paper, index, registry, top_n=top_related)

        return {
            "paper": asdict(paper),
            "cluster_suggestions": [asdict(item) for item in clusters],
            "related_papers": [asdict(item) for item in related],
        }
    except Exception as exc:  # pragma: no cover - exercised via failure tests
        return _tool_error(exc)


def list_clusters() -> list[dict[str, Any]] | dict[str, str]:
    """List all topic clusters with their bindings."""
    try:
        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        return [asdict(cluster) for cluster in registry.list()]
    except Exception as exc:  # pragma: no cover - exercised via failure tests
        return _tool_error(exc)


def show_cluster(slug: str) -> dict[str, Any]:
    """Show detailed info for a cluster including sync status."""
    try:
        slug = _validate_mcp_args(slug=slug)["slug"]
        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config
        from research_hub.vault.sync import compute_sync_status

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        cluster = registry.get(slug)
        if cluster is None:
            return {"error": f"Cluster not found: {slug}"}

        status = compute_sync_status(
            cluster,
            None,
            cfg.raw,
            nlm_cache_path=cfg.research_hub_dir / "nlm_cache.json",
        )
        payload = asdict(cluster)
        payload["sync_status"] = {
            **asdict(status),
            "obsidian_only": [str(path) for path in status.obsidian_only],
        }
        return payload
    except Exception as exc:  # pragma: no cover - exercised via failure tests
        return _tool_error(exc)


def export_citation(
    identifier: str | None = None,
    cluster: str | None = None,
    format: str = "bibtex",
) -> str | dict[str, str]:
    """Export citation in BibTeX, BibLaTeX, RIS, or CSL-JSON format."""
    try:
        validated = _validate_mcp_args(identifier=identifier, cluster=cluster)
        identifier = validated["identifier"]
        cluster = validated["cluster"]
        from contextlib import redirect_stdout
        import io

        from research_hub.cli import _cite

        buf = io.StringIO()
        with redirect_stdout(buf):
            _cite(identifier, cluster, format, None)
        return buf.getvalue()
    except Exception as exc:  # pragma: no cover - exercised via failure tests
        return _tool_error(exc)


def _cluster_rebind_propose_impl(cluster_slug: str = "") -> dict:
    try:
        if cluster_slug:
            cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.cluster_rebind import emit_rebind_prompt

        cfg = get_config()
        report = emit_rebind_prompt(cfg)
        move_match = re.search(r"## Proposed moves .*?```json\s*\n(.*?)\n```", report, re.DOTALL)
        moves = json.loads(move_match.group(1)) if move_match else []
        if cluster_slug:
            moves = [move for move in moves if cluster_slug in str(move.get("dst", ""))]
        return {"cluster": cluster_slug or "(all)", "count": len(moves), "moves": moves}
    except Exception as exc:
        return _tool_error(exc)


def _cluster_rebind_apply_impl(report_path: str, dry_run: bool = True, auto_create_new: bool = False) -> dict:
    try:
        from pathlib import Path

        from research_hub.cluster_rebind import apply_rebind

        cfg = get_config()
        result = apply_rebind(cfg, Path(report_path), dry_run=dry_run, auto_create_new=auto_create_new)
        return {
            "moved": len(result.moved),
            "skipped": len(result.skipped),
            "errors": len(result.errors),
            "log_path": result.log_path,
            "dry_run": dry_run,
        }
    except Exception as exc:
        return _tool_error(exc)


def _cluster_rebind_list_orphans_impl(folder: str = "") -> dict:
    try:
        from research_hub.clusters import ClusterRegistry

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        bound_dirs = {(cluster.obsidian_subfolder or cluster.slug) for cluster in registry.list()}
        orphans: list[str] = []
        if cfg.raw.exists():
            for sub in cfg.raw.iterdir():
                if not sub.is_dir() or sub.name.startswith(".") or sub.name in {"pdfs", "attachments"}:
                    continue
                if sub.name in bound_dirs:
                    continue
                if folder and sub.name != folder:
                    continue
                for md in sub.glob("*.md"):
                    orphans.append(md.relative_to(cfg.raw).as_posix())
        return {"folder": folder or "(all)", "count": len(orphans), "papers": orphans[:200]}
    except Exception as exc:
        return _tool_error(exc)


def _cluster_rebind_status_impl() -> dict:
    try:
        from research_hub.cluster_rebind import emit_rebind_prompt

        cfg = get_config()
        report = emit_rebind_prompt(cfg)
        move_match = re.search(r"## Proposed moves .*?```json\s*\n(.*?)\n```", report, re.DOTALL)
        proposals = json.loads(move_match.group(1)) if move_match else []
        new_cluster_match = re.search(r"new_cluster_proposals\s*```json\s*\n(.*?)\n```", report, re.DOTALL)
        new_clusters = json.loads(new_cluster_match.group(1)) if new_cluster_match else []
        list_result = _cluster_rebind_list_orphans_impl()
        total_orphans = int(list_result.get("count", 0))
        return {
            "total_orphans": total_orphans,
            "proposed_to_existing_clusters": len(proposals),
            "new_clusters_proposed": len(new_clusters),
            "stuck": total_orphans - len(proposals),
        }
    except Exception as exc:
        return _entrypoint_tool_error(exc)


def _cluster_rebind_dispatch(
    action: str = "propose",
    cluster_slug: str = "",
    report_path: str = "",
    dry_run: bool = True,
    auto_create_new: bool = False,
    folder: str = "",
) -> dict:
    if action == "propose":
        return _cluster_rebind_propose_impl(cluster_slug=cluster_slug)
    if action == "apply":
        if not report_path:
            return {"error": "report_path is required when action='apply'"}
        return _cluster_rebind_apply_impl(
            report_path=report_path,
            dry_run=dry_run,
            auto_create_new=auto_create_new,
        )
    if action == "list_orphans":
        return _cluster_rebind_list_orphans_impl(folder=folder)
    if action == "status":
        return _cluster_rebind_status_impl()
    return {
        "error": (
            f"Invalid action: {action!r}. Expected one of "
            "['propose', 'apply', 'list_orphans', 'status']."
        )
    }


@mcp.tool()
def cluster_rebind(
    action: str = "propose",
    cluster_slug: str = "",
    report_path: str = "",
    dry_run: bool = True,
    auto_create_new: bool = False,
    folder: str = "",
) -> dict:
    """Run the cluster-rebind workflow specified by ``action``.

    Single entrypoint that consolidates four legacy rebind operations
    (propose / apply / list_orphans / status) into one tool with an
    ``action`` discriminator. Replaces the deprecated aliases
    ``propose_cluster_rebind`` / ``apply_cluster_rebind`` /
    ``list_orphan_papers`` / ``summarize_rebind_status``, which are
    gated behind ``RESEARCH_HUB_MCP_INCLUDE_DEPRECATED=1`` and slated
    for removal in v2.0.0.

    When to use:
    - After ingest leaves orphan paper notes that don't match any
      active cluster, and you want to plan moves before touching files.
    - After a manual cluster rename, when existing paper notes still
      reference the old slug.
    - Periodic vault hygiene: surface stuck or low-confidence orphans
      via ``action='status'``.

    When NOT to use:
    - You want to delete clusters wholesale, not rebind their papers;
      use ``research-hub clusters delete`` (CLI) instead.
    - You want to archive papers carrying a label; use
      ``prune_cluster`` instead.

    Args:
        action: Which rebind sub-step to run. One of:
            ``'propose'`` (write a draft rebind report to disk),
            ``'apply'`` (execute moves from a report — requires
            ``report_path``), ``'list_orphans'`` (return orphan paper
            paths, optionally filtered by ``folder``), or ``'status'``
            (one-shot summary of orphans + open proposals). Defaults
            to ``'propose'``.
        cluster_slug: Limit ``propose`` / ``status`` to one cluster's
            papers. Empty string (default) means all clusters.
        report_path: Path to a rebind report emitted by a prior
            ``action='propose'``. Required for ``action='apply'``;
            ignored otherwise.
        dry_run: When ``action='apply'``, report the moves without
            touching the filesystem. Defaults to ``True`` — pass
            ``False`` to actually move files.
        auto_create_new: When ``action='apply'``, allow the apply step
            to create previously-unknown cluster folders for
            high-confidence new-cluster proposals. Defaults to
            ``False``.
        folder: When ``action='list_orphans'``, restrict the result to
            papers under this ``raw/`` subdirectory. Empty string
            (default) returns all orphans.

    Returns:
        dict shaped by ``action`` (no wrapping ``ok``/``action`` keys
        — caller checks the action-specific keys directly, or
        ``error`` on failure):
            - ``propose``: ``cluster`` (str, echoes input or
              ``"(all)"``), ``count`` (int), ``moves`` (list of
              dicts; each carries at minimum a ``dst`` field plus the
              keys emitted by the rebind report parser)
            - ``apply``: ``moved`` (int, count of moved files),
              ``skipped`` (int), ``errors`` (int, count of errors —
              NOT the list itself), ``log_path`` (str), ``dry_run``
              (bool)
            - ``list_orphans``: ``folder`` (str, echoes input or
              ``"(all)"``), ``count`` (int, total — may exceed
              ``papers`` length), ``papers`` (list of str, capped at
              200 entries)
            - ``status``: ``total_orphans`` (int),
              ``proposed_to_existing_clusters`` (int),
              ``new_clusters_proposed`` (int), ``stuck`` (int)
            - on error / invalid action: ``error`` (str)

    Example:
        >>> cluster_rebind(action="status")
        {"total_orphans": 4, "proposed_to_existing_clusters": 2,
         "new_clusters_proposed": 1, "stuck": 2}
    """
    return _cluster_rebind_dispatch(
        action=action,
        cluster_slug=cluster_slug,
        report_path=report_path,
        dry_run=dry_run,
        auto_create_new=auto_create_new,
        folder=folder,
    )


@_deprecated_mcp_tool()
def propose_cluster_rebind(cluster_slug: str = "") -> dict:
    """Propose rebind moves through the deprecated alias.
    Alias for cluster_rebind(action='propose').
    When to use: when legacy MCP clients still call this alias.
    When NOT to use: for new calls; use ``cluster_rebind(action='propose')``.
    Args: cluster_slug: optional cluster filter; empty means all proposed moves.
    Returns: keys cluster, count, moves, error.
    Example:
        >>> propose_cluster_rebind("my-topic")
        {"cluster": "my-topic", "count": 1, ...}
    """
    _warn_mcp_deprecated_alias(
        "propose_cluster_rebind",
        "cluster_rebind(action='propose')",
    )
    return _cluster_rebind_dispatch(action="propose", cluster_slug=cluster_slug)


@_deprecated_mcp_tool()
def apply_cluster_rebind(report_path: str, dry_run: bool = True, auto_create_new: bool = False) -> dict:
    """Deprecated alias for cluster_rebind(action='apply')."""
    _warn_mcp_deprecated_alias(
        "apply_cluster_rebind",
        "cluster_rebind(action='apply')",
    )
    return _cluster_rebind_dispatch(
        action="apply",
        report_path=report_path,
        dry_run=dry_run,
        auto_create_new=auto_create_new,
    )


@_deprecated_mcp_tool()
def list_orphan_papers(folder: str = "") -> dict:
    """Deprecated alias for cluster_rebind(action='list_orphans')."""
    _warn_mcp_deprecated_alias(
        "list_orphan_papers",
        "cluster_rebind(action='list_orphans')",
    )
    return _cluster_rebind_dispatch(action="list_orphans", folder=folder)


@_deprecated_mcp_tool()
def summarize_rebind_status() -> dict:
    """Deprecated alias for cluster_rebind(action='status')."""
    _warn_mcp_deprecated_alias(
        "summarize_rebind_status",
        "cluster_rebind(action='status')",
    )
    return _cluster_rebind_dispatch(action="status")


@mcp.tool()
def build_citation(doi_or_slug: str, style: str = "apa") -> dict:
    """Return an inline citation string for a paper."""
    try:
        doi_or_slug = _validate_mcp_args(doi_or_slug=doi_or_slug)["doi_or_slug"]
        from research_hub.config import get_config
        from research_hub.writing import (
            build_inline_citation,
            build_markdown_citation,
            resolve_paper_meta,
        )

        cfg = get_config()
        meta = resolve_paper_meta(cfg, doi_or_slug)
        return {
            "status": "ok",
            "inline": build_inline_citation(meta, style=style),
            "markdown": build_markdown_citation(meta),
        }
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def list_quotes(cluster_slug: str | None = None) -> dict:
    """List captured quotes, optionally filtered by cluster."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.writing import load_all_quotes

        cfg = get_config()
        quotes = load_all_quotes(cfg)
        if cluster_slug is not None:
            quotes = [quote for quote in quotes if quote.cluster_slug == cluster_slug]
        return {"status": "ok", "count": len(quotes), "quotes": [asdict(quote) for quote in quotes]}
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def capture_quote(slug: str, page: str, text: str, context: str = "") -> dict:
    """Persist a quote to <vault>/.research_hub/quotes/<slug>.md."""
    try:
        slug = _validate_mcp_args(slug=slug)["slug"]
        from research_hub.config import get_config
        from research_hub.writing import Quote, resolve_paper_meta, save_quote

        cfg = get_config()
        meta = resolve_paper_meta(cfg, slug)
        quote = Quote(
            slug=str(meta.get("slug", slug) or slug),
            doi=str(meta.get("doi", "") or ""),
            title=str(meta.get("title", slug) or slug),
            authors=str(meta.get("authors", "") or ""),
            year=str(meta.get("year", "") or ""),
            cluster_slug=str(meta.get("topic_cluster", "") or ""),
            page=page,
            text=text,
            context_note=context,
        )
        path = save_quote(cfg, quote)
        return {"status": "ok", "path": str(path), "quote": asdict(quote)}
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def compose_draft(
    cluster_slug: str,
    outline: list[str] | None = None,
    quote_slugs: list[str] | None = None,
    style: str = "apa",
    include_bibliography: bool = True,
) -> dict:
    """Assemble captured quotes into a markdown draft."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.drafting import DraftRequest, compose_draft as _compose_draft

        cfg = get_config()
        request = DraftRequest(
            cluster_slug=cluster_slug,
            outline=list(outline or []),
            quote_slugs=list(quote_slugs or []),
            style=style,
            include_bibliography=include_bibliography,
        )
        result = _compose_draft(cfg, request)
        return {
            "status": "ok",
            "path": str(result.path),
            "cluster_slug": result.cluster_slug,
            "quote_count": result.quote_count,
            "cited_paper_count": result.cited_paper_count,
            "section_count": result.section_count,
            "markdown_preview": result.markdown[:600],
        }
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def get_references(identifier: str, limit: int = 20) -> list[dict[str, Any]] | dict[str, str]:
    """List papers cited by the given paper (its bibliography)."""
    try:
        identifier = _validate_mcp_args(identifier=identifier)["identifier"]
        from research_hub.citation_graph import CitationGraphClient

        client = CitationGraphClient()
        return [asdict(node) for node in client.get_references(identifier, limit=limit)]
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def get_citations(identifier: str, limit: int = 20) -> list[dict[str, Any]] | dict[str, str]:
    """List papers that cite the given paper (forward citations).

    Delegates to ``research_hub.citation_graph.CitationGraphClient``
    (Semantic Scholar Graph API).

    Args:
        identifier: a DOI (``10.xxxx/...``), arXiv id (``2401.12345``),
            or Semantic Scholar paper id. Bare titles are NOT accepted.
        limit: max results (default 20).

    Returns: a list of ``CitationNode`` dicts — each has
    ``{paper_id, title, doi, year, authors, venue, citation_count,
    url, pdf_url}`` — or ``{"error": ...}`` on failure (bad
    identifier / upstream down).
    """
    try:
        identifier = _validate_mcp_args(identifier=identifier)["identifier"]
        from research_hub.citation_graph import CitationGraphClient

        client = CitationGraphClient()
        return [asdict(node) for node in client.get_citations(identifier, limit=limit)]
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def run_doctor() -> list[dict[str, Any]] | dict[str, str]:
    """Run health checks on the research-hub installation."""
    try:
        from research_hub.doctor import run_doctor as doctor_run

        return [asdict(item) for item in doctor_run()]
    except Exception as exc:  # pragma: no cover - exercised via failure tests
        return _tool_error(exc)


def get_config_info() -> dict[str, Any]:
    """Show current configuration paths and settings."""
    try:
        from research_hub.config import _resolve_config_path, get_config

        cfg = get_config()
        config_path = _resolve_config_path()
        return {
            "config_path": str(config_path) if config_path else None,
            "vault_root": str(cfg.root),
            "research_hub_dir": str(cfg.research_hub_dir),
            "raw_dir": str(cfg.raw),
            "clusters_file": str(cfg.clusters_file),
        }
    except Exception as exc:  # pragma: no cover - exercised via failure tests
        return _tool_error(exc)


def remove_paper(identifier: str, include_zotero: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """Remove a paper from the vault, optionally deleting its Zotero item too."""
    try:
        identifier = _validate_mcp_args(identifier=identifier)["identifier"]
        from research_hub.operations import remove_paper as _remove

        return _remove(identifier, include_zotero=include_zotero, dry_run=dry_run)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def mark_paper(slug: str, status: str) -> dict[str, Any]:
    """Update the reading status of a paper note.

    Delegates to ``research_hub.operations.mark_paper``.

    Args:
        slug: the paper note slug (lowercase ``[a-z0-9_-]``).
        status: one of ``unread`` | ``reading`` | ``deep-read`` |
            ``cited`` (``research_hub.operations.VALID_STATUSES``).
            Written to the note's ``status`` frontmatter field. An
            unrecognised value raises ValueError → ``{"error": ...}``.

    Returns: ``{"updated": [<note paths>], "status": <status>}`` on
    success, or ``{"error": ...}`` on failure.
    """
    try:
        slug = _validate_mcp_args(slug=slug)["slug"]
        from research_hub.operations import mark_paper as _mark

        return _mark(slug, status)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def move_paper(slug: str, to_cluster: str) -> dict[str, Any]:
    """Move a paper note from its current cluster to another.

    Delegates to ``research_hub.operations.move_paper``.

    Args:
        slug: paper note slug (lowercase ``[a-z0-9_-]``).
        to_cluster: destination cluster slug. The note's ``.md``
            file is moved on disk into the destination cluster dir.

    Returns on success a dict with ``from`` / ``to`` / ``cluster`` /
    ``old_cluster`` plus deep-sync status: ``frontmatter_updated``,
    ``body_refs_updated``, ``old_links_cleaned``, ``target_links``,
    ``dedup_synced``, ``dedup_removed``, and ``sync_warnings`` (a list of
    non-fatal degraded-sync messages — empty when the move synced cleanly).
    Returns ``{"error": ...}`` on failure.
    """
    try:
        validated = _validate_mcp_args(slug=slug, to_cluster=to_cluster)
        slug = validated["slug"]
        to_cluster = validated["to_cluster"]
        from research_hub.operations import move_paper as _move

        return _move(slug, to_cluster)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def add_paper(
    identifier: str,
    cluster: str | None = None,
    no_zotero: bool = False,
    skip_verify: bool = False,
) -> dict:
    """Fetch a paper by DOI/arXiv ID and ingest it (one-shot)."""
    validated = _validate_mcp_args(identifier=identifier, cluster=cluster)
    identifier = validated["identifier"]
    cluster = validated["cluster"]
    try:
        from research_hub.operations import add_paper as _add

        return _add(
            identifier,
            cluster=cluster,
            no_zotero=no_zotero,
            skip_verify=skip_verify,
        )
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def import_folder_tool(folder: str, cluster_slug: str, dry_run: bool = False) -> dict:
    """Walk a local folder and ingest non-DOI files as document notes."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import require_config
        from research_hub.importer import import_folder

        cfg = require_config()
        report = import_folder(cfg, folder, cluster_slug=cluster_slug, dry_run=dry_run)
        return {
            "cluster": cluster_slug,
            "imported": report.imported_count,
            "skipped": report.skipped_count,
            "failed": report.failed_count,
            "entries": [
                {
                    "file": str(entry.path),
                    "status": entry.status,
                    "slug": entry.slug,
                    "error": entry.error,
                }
                for entry in report.entries
            ],
        }
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def search_vault(
    query: str,
    cluster: str | None = None,
    status: str | None = None,
    full_text: bool = False,
) -> list[dict[str, Any]] | dict[str, str]:
    """Search local vault notes by title or full text."""
    try:
        cluster = _validate_mcp_args(cluster=cluster)["cluster"]
        from research_hub.vault_search import search_vault as _search

        return _search(query, cluster=cluster, status=status, full_text=full_text)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def merge_clusters(source: str, into: str) -> dict[str, Any]:
    """Merge all papers from one cluster into another, tombstoning the source.

    Delegates to ``research_hub.clusters.ClusterRegistry.merge``.

    Args:
        source: slug of the cluster to drain.
        into: slug of the surviving destination cluster.

    Effect: every ``*.md`` note under ``source`` is moved to ``into``
    atomically (any failure rolls back, so the merge is all-or-nothing). The
    source is NOT deleted — it is kept as a ``status="merged"`` tombstone with
    ``merged_into`` set and hidden from the active cluster list, so a later
    re-ingest on the source's seed query redirects to ``into`` instead of
    re-creating the merged-away cluster. A missing source/target raises
    ValueError → ``{"error": ...}``.

    Returns: ``{"source": <slug>, "target": <slug>, "moved": <int>}``
    on success, or ``{"error": ...}``.
    """
    try:
        validated = _validate_mcp_args(source=source, into=into)
        source = validated["source"]
        into = validated["into"]
        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        return registry.merge(source, into, vault_raw=cfg.raw)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def split_cluster(source: str, query: str, new_name: str) -> dict[str, Any]:
    """Split a source cluster into a new cluster based on title keyword overlap."""
    try:
        source = _validate_mcp_args(source=source)["source"]
        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        return registry.split(source, query, new_name, vault_raw=cfg.raw)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def suggest_cluster_split(
    cluster_slug: str,
    min_community_size: int = 8,
    max_communities: int = 8,
) -> dict:
    """Analyze a cluster's citation graph and suggest sub-topic splits."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.analyze import suggest_split
        from research_hub.config import get_config

        cfg = get_config()
        return asdict(
            suggest_split(
                cfg,
                cluster_slug,
                min_community_size=min_community_size,
                max_communities=max_communities,
            )
        )
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def get_topic_digest(
    cluster_slug: str, limit: int = 10, offset: int = 0, include_markdown: bool = False
) -> dict[str, Any]:
    """Return papers in a cluster (paginated) plus an optional markdown digest.

    P1-5c: ``papers`` is paginated (default 10; pass ``limit=0`` for all) and the
    full markdown digest is opt-in (``include_markdown=True``). Shipping every
    paper + the full prose by default was a large, rarely-needed token cost.
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.topic import get_topic_digest as _digest

        cfg = get_config()
        digest = _digest(cfg, cluster_slug)
        page = digest.papers[offset:] if limit <= 0 else digest.papers[offset:offset + limit]
        result = {
            "cluster_slug": digest.cluster_slug,
            "cluster_title": digest.cluster_title,
            "paper_count": digest.paper_count,
            "papers": [asdict(paper) for paper in page],
            "returned": len(page),
            "offset": offset,
            "limit": limit,
        }
        if include_markdown:
            result["markdown"] = digest.to_markdown()
        return result
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def write_topic_overview(cluster_slug: str, markdown: str, overwrite: bool = False) -> dict[str, Any]:
    """Write a topic overview markdown file for a cluster."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.topic import overview_path

        cfg = get_config()
        path = overview_path(cfg, cluster_slug)
        if path.exists() and not overwrite:
            return {
                "ok": False,
                "reason": f"overview already exists at {path}; pass overwrite=True to replace",
            }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown, encoding="utf-8")
        return {"ok": True, "path": str(path), "bytes": len(markdown.encode("utf-8"))}
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def read_topic_overview(cluster_slug: str) -> dict[str, Any]:
    """Return the current topic overview markdown for a cluster, if present."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.topic import read_overview

        cfg = get_config()
        content = read_overview(cfg, cluster_slug)
        if content is None:
            return {"ok": False, "reason": "no overview found"}
        return {"ok": True, "markdown": content}
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def propose_subtopics(cluster_slug: str, target_count: int = 5) -> dict:
    """Build the Phase 1 sub-topic proposal prompt for an AI to consume."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.topic import emit_propose_prompt, get_topic_digest

        cfg = get_config()
        prompt = emit_propose_prompt(cfg, cluster_slug, target_count=target_count)
        digest = get_topic_digest(cfg, cluster_slug)
        return {
            "prompt": prompt,
            "paper_count": digest.paper_count,
            "target_count": target_count,
        }
    except Exception as exc:
        return _tool_error(exc)


def emit_assignment_prompt(cluster_slug: str, subtopics: list[dict]) -> dict:
    """Build the topic-build Phase 2 (sub-topic assignment) LLM prompt.

    Part of the multi-phase ``topic build`` flow: Phase 1 proposes
    sub-topics for a cluster; Phase 2 (this tool) emits the prompt
    that asks an LLM to assign each paper to one of those
    sub-topics.

    Args:
        cluster_slug: the cluster being organised.
        subtopics: list of dicts matching
            ``research_hub.topic.SubtopicProposal`` — i.e.
            ``{"slug": str, "title": str, "description": str}``
            (``description`` optional, defaults to ``""``).

    Returns: ``{"prompt": <str>, "paper_count": <int>}`` — the
    prompt text ready to hand to an LLM CLI plus the
    cluster's paper count — or ``{"error": ...}``. This tool does
    NOT call an LLM itself; it only constructs the prompt text.
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.topic import SubtopicProposal, emit_assign_prompt, get_topic_digest

        cfg = get_config()
        props = [SubtopicProposal(**item) for item in subtopics]
        prompt = emit_assign_prompt(cfg, cluster_slug, props)
        digest = get_topic_digest(cfg, cluster_slug)
        return {"prompt": prompt, "paper_count": digest.paper_count}
    except Exception as exc:
        return _tool_error(exc)


def apply_subtopic_assignments(cluster_slug: str, assignments: dict) -> dict:
    """Write subtopics frontmatter to each paper note."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.topic import apply_assignments

        cfg = get_config()
        report = apply_assignments(cfg, cluster_slug, assignments)
        return {
            "ok": True,
            "updated_count": len(report),
            "assignments": report,
        }
    except Exception as exc:
        return _tool_error(exc)


def build_topic_notes(cluster_slug: str) -> dict:
    """Generate topics/NN_<slug>.md files from paper frontmatter."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.topic import build_subtopic_notes

        cfg = get_config()
        written = build_subtopic_notes(cfg, cluster_slug)
        return {
            "ok": True,
            "written": [str(path) for path in written],
            "count": len(written),
        }
    except Exception as exc:
        return _tool_error(exc)


def list_topic_notes(cluster_slug: str) -> dict:
    """List existing sub-topic notes for a cluster."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.topic import list_subtopics

        cfg = get_config()
        descriptors = list_subtopics(cfg, cluster_slug)
        return {
            "ok": True,
            "subtopics": [
                {
                    "slug": item.slug,
                    "title": item.title,
                    "paper_count": item.paper_count,
                    "path": str(item.path),
                }
                for item in descriptors
            ],
        }
    except Exception as exc:
        return _tool_error(exc)


def fit_check_prompt(
    cluster_slug: str,
    candidates: list[dict],
    definition: str | None = None,
) -> dict:
    """Build the Gate 1 fit-check prompt for an AI to score."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.fit_check import emit_prompt

        cfg = get_config()
        prompt = emit_prompt(cluster_slug, candidates, definition=definition, cfg=cfg)
        return {"prompt": prompt, "candidate_count": len(candidates)}
    except Exception as exc:
        return _tool_error(exc)


def fit_check_apply(
    cluster_slug: str,
    candidates: list[dict],
    scores: list[dict],
    threshold: int = 3,
) -> dict:
    """Consume AI scores, filter candidates, write rejected sidecar."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.fit_check import apply_scores

        cfg = get_config()
        report = apply_scores(cluster_slug, candidates, scores, threshold=threshold, cfg=cfg)
        return {
            "cluster_slug": report.cluster_slug,
            "threshold": report.threshold,
            "candidates_in": report.candidates_in,
            "accepted": [item.to_dict() for item in report.accepted],
            "rejected": [item.to_dict() for item in report.rejected],
        }
    except Exception as exc:
        return _tool_error(exc)


def fit_check_audit(cluster_slug: str) -> dict:
    """Parse the latest NotebookLM briefing for off-topic flags.
    Audits briefing text before fit_check_drift.
    When to use: after NotebookLM flags papers.
    When NOT to use: to emit scoring prompts; use ``fit_check_emit`` instead.
    Args: cluster_slug: cluster whose briefing is audited.
    Returns: keys ok, cluster_slug, flagged, reason, error.
    Example:
        >>> fit_check_audit("my-topic")
        {"ok": True, "flagged": [...]}
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.fit_check import parse_nlm_off_topic
        from research_hub.notebooklm.upload import read_latest_briefing

        cfg = get_config()
        briefing = read_latest_briefing(cluster_slug, cfg)
        flagged = parse_nlm_off_topic(briefing)
        return {"ok": True, "cluster_slug": cluster_slug, "flagged": flagged}
    except FileNotFoundError:
        return {"ok": False, "reason": "no briefing found"}
    except Exception as exc:
        return _tool_error(exc)


def fit_check_drift(cluster_slug: str, threshold: int = 3) -> dict:
    """Emit a drift-check prompt for the current cluster overview.
    Re-scores papers after fit_check_audit.
    When to use: when an overview changed and papers may not fit.
    When NOT to use: to apply scores; use fit_check_apply instead.
    Args: cluster_slug: cluster; threshold: accepted score cutoff, default 3.
    Returns: keys cluster_slug, paper_count, threshold, prompt, error.
    Example:
        >>> fit_check_drift("my-topic", threshold=3)
        {"cluster_slug": "my-topic", "prompt": "..."}
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.fit_check import drift_check

        cfg = get_config()
        return drift_check(cfg, cluster_slug, threshold=threshold)
    except Exception as exc:
        return _tool_error(exc)


def autofill_emit(cluster_slug: str) -> dict:
    """Build an autofill prompt for paper notes with TODO bodies.
    Emits the JSON prompt for autofill_apply.
    When to use: after ingest creates notes with abstracts but TODO content.
    When NOT to use: to write AI output; use autofill_apply instead.
    Args: cluster_slug: cluster whose notes are scanned for TODO placeholders.
    Returns: keys prompt, paper_count, error.
    Example:
        >>> autofill_emit("my-topic")
        {"paper_count": 3}
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.autofill import emit_autofill_prompt, find_todo_papers
        from research_hub.config import get_config

        cfg = get_config()
        papers = find_todo_papers(cfg, cluster_slug)
        return {
            "prompt": emit_autofill_prompt(cfg, cluster_slug),
            "paper_count": len(papers),
        }
    except Exception as exc:
        return _tool_error(exc)


def autofill_apply(cluster_slug: str, scored: list[dict] | dict) -> dict:
    """Apply AI-authored autofill sections to paper notes.
    Consumes autofill_emit JSON and updates notes.
    When to use: after an AI returns summaries for an autofill prompt.
    When NOT to use: to generate prompts; use ``autofill_emit`` instead.
    Args: cluster_slug: cluster to update; scored: list or ``{"papers": [...]}``.
    Returns: keys cluster_slug, candidate_count, filled, skipped, missing, error.
    Example:
        >>> autofill_apply("my-topic", {"papers": [{"slug": "paper-1"}]})
        {"cluster_slug": "my-topic", "filled": []}
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.autofill import apply_autofill
        from research_hub.config import get_config

        cfg = get_config()
        result = apply_autofill(cfg, cluster_slug, scored)
        return {
            "cluster_slug": result.cluster_slug,
            "candidate_count": result.candidate_count,
            "filled": result.filled,
            "skipped": result.skipped,
            "missing": result.missing,
        }
    except Exception as exc:
        return _tool_error(exc)


@mcp.tool()
def list_crystals(cluster_slug: str) -> dict:
    """List all pre-computed crystal answers for a cluster."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub import crystal
        from research_hub.config import get_config

        cfg = get_config()
        crystals = crystal.list_crystals(cfg, cluster_slug)
        staleness = crystal.check_staleness(cfg, cluster_slug)
        return {
            "cluster": cluster_slug,
            "crystals": [
                {
                    "slug": item.question_slug,
                    "question": item.question,
                    "tldr": item.tldr,
                    "confidence": item.confidence,
                    "based_on_paper_count": item.based_on_paper_count,
                    "last_generated": item.last_generated,
                    "stale": staleness.get(item.question_slug, crystal.CrystalStaleness(item.question_slug, [], [], 0.0, False)).stale,
                }
                for item in crystals
            ],
        }
    except Exception as exc:
        return _entrypoint_tool_error(exc, str(cluster_slug))


@mcp.tool()
def read_crystal(cluster_slug: str, crystal_slug: str, level: str = "gist") -> dict:
    """Read a specific crystal at the requested detail level."""
    validated = _validate_mcp_args(cluster_slug=cluster_slug, crystal_slug=crystal_slug)
    cluster_slug = validated["cluster_slug"]
    crystal_slug = validated["crystal_slug"]
    try:
        from research_hub import crystal
        from research_hub.config import get_config

        cfg = get_config()
        item = crystal.read_crystal(cfg, cluster_slug, crystal_slug)
        if item is None:
            return {"status": "not_found", "cluster": cluster_slug, "slug": crystal_slug}
        answer = item.tldr if level == "tldr" else item.full if level == "full" else item.gist
        result = {
            "status": "ok",
            "cluster": cluster_slug,
            "slug": item.question_slug,
            "question": item.question,
            "level": level,
            "answer": answer,
            "based_on_paper_count": item.based_on_paper_count,
            "last_generated": item.last_generated,
            "confidence": item.confidence,
        }
        # Detail-gated projection (P1-5b): the full based_on_papers slug list +
        # per-claim evidence + see_also are token weight a tldr/gist caller
        # rarely needs (based_on_paper_count conveys the provenance scale). Only
        # ship them at level="full".
        if level == "full":
            result["evidence"] = [{"claim": ev.claim, "papers": ev.papers} for ev in item.evidence]
            result["based_on_papers"] = item.based_on_papers
            result["see_also"] = item.see_also
        return result
    except Exception as exc:
        return _entrypoint_tool_error(exc, str(cluster_slug))


@mcp.tool()
def emit_crystal_prompt(cluster_slug: str, question_slugs: list[str] | None = None) -> dict:
    """Emit the markdown prompt the calling AI should answer to generate crystals."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub import crystal
        from research_hub.config import get_config

        cfg = get_config()
        return {"cluster": cluster_slug, "prompt": crystal.emit_crystal_prompt(cfg, cluster_slug, question_slugs=question_slugs)}
    except Exception as exc:
        return _tool_error(exc)


@mcp.tool()
def apply_crystals(cluster_slug: str, crystals_json: dict) -> dict:
    """Persist crystal answers to hub/<cluster>/crystals/<slug>.md."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub import crystal
        from research_hub.config import get_config

        cfg = get_config()
        return crystal.apply_crystals(cfg, cluster_slug, crystals_json).to_dict()
    except Exception as exc:
        return _tool_error(exc)


@mcp.tool()
def summarize_cluster(
    cluster_slug: str,
    llm_cli: str = "",
    apply: bool = False,
    write_zotero: bool = True,
    write_obsidian: bool = True,
) -> dict:
    """Generate per-paper Key Findings + Methodology + Relevance via LLM CLI.

    For each paper in `cluster_slug`, builds a prompt from the abstract and
    invokes the detected LLM CLI (`claude`, `codex`, or `gemini` — pass
    `llm_cli` to override). With `apply=False` (default), returns the parsed
    JSON without writing. With `apply=True`, writes back to BOTH the Obsidian
    markdown blocks and the Zotero child note for each paper.

    Use when: user says "summarize this cluster's papers", "fill the TODO
    Findings", or after `auto` ingest before scanning the vault.

    No LLM CLI on PATH: prompt-only success; the prompt is saved to
    artifacts/<slug>/summarize-prompt.md. No summaries were generated or applied,
    even with apply=True. Re-running --apply does not import external summaries.
    If the native host agent has available, authorized tools, it can read the
    saved prompt and return readable abstract-based summaries, not full-text
    validation. Saving them requires a selected, separately authorized supported
    destination operation. apply_cluster_summaries defaults to writing both
    Obsidian and Zotero; it is not an automatically authorized fallback.
    If that route is unavailable, preserve the readable result and report saving
    as pending; do not ask the researcher to author JSON.

    Returns ``{cluster_slug, ok, error, cli_used, prompt_path, apply_result}``.
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub import summarize as summarize_mod
        from research_hub.config import get_config

        cfg = get_config()
        report = summarize_mod.summarize_cluster(
            cfg,
            cluster_slug,
            llm_cli=llm_cli or None,
            apply=apply,
            write_zotero=write_zotero,
            write_obsidian=write_obsidian,
            provenance="legacy_mcp_apply_invocation",
        )
        return report.to_dict()
    except Exception as exc:
        return _tool_error(exc)


@mcp.tool()
def apply_cluster_summaries(cluster_slug: str, summaries_json: dict) -> dict:
    """Persist a JSON payload of per-paper summaries (when LLM was invoked
    out-of-band) to Obsidian + Zotero. The payload shape matches the
    `summarize_cluster` prompt's expected output: `{summaries: [...]}`.
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub import summarize as summarize_mod
        from research_hub.config import get_config

        cfg = get_config()
        result = summarize_mod.apply_summaries(cfg, cluster_slug, summaries_json, provenance="legacy_mcp_apply_invocation")
        return result.to_dict()
    except Exception as exc:
        return _tool_error(exc)


@mcp.tool()
def check_crystal_staleness(cluster_slug: str) -> dict:
    """Check how many crystals are stale (>10% cluster paper delta since generation)."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub import crystal
        from research_hub.config import get_config

        cfg = get_config()
        staleness = crystal.check_staleness(cfg, cluster_slug)
        return {"cluster": cluster_slug, "crystals": {slug: item.to_dict() for slug, item in staleness.items()}}
    except Exception as exc:
        return _tool_error(exc)


def _memory_entities_impl(cluster: str) -> dict:
    try:
        cluster = _validate_mcp_args(cluster=cluster)["cluster"]
        from research_hub.memory import list_entities as _list

        cfg = get_config()
        items = _list(cfg, cluster)
        return {"cluster": cluster, "count": len(items), "entities": [item.to_dict() for item in items]}
    except Exception as exc:
        return _tool_error(exc)


def _memory_claims_impl(cluster: str, min_confidence: str = "low") -> dict:
    try:
        cluster = _validate_mcp_args(cluster=cluster)["cluster"]
        from research_hub.memory import list_claims as _list

        cfg = get_config()
        rank = {"high": 3, "medium": 2, "low": 1}
        threshold = rank.get(min_confidence, 1)
        items = [item for item in _list(cfg, cluster) if rank.get(item.confidence, 1) >= threshold]
        return {"cluster": cluster, "count": len(items), "claims": [item.to_dict() for item in items]}
    except Exception as exc:
        return _tool_error(exc)


def _memory_methods_impl(cluster: str) -> dict:
    try:
        cluster = _validate_mcp_args(cluster=cluster)["cluster"]
        from research_hub.memory import list_methods as _list

        cfg = get_config()
        items = _list(cfg, cluster)
        return {"cluster": cluster, "count": len(items), "methods": [item.to_dict() for item in items]}
    except Exception as exc:
        return _tool_error(exc)


def _memory_all_impl(cluster: str) -> dict:
    try:
        cluster = _validate_mcp_args(cluster=cluster)["cluster"]
        from research_hub.memory import read_memory

        cfg = get_config()
        memory = read_memory(cfg, cluster)
        if memory is None:
            return {
                "cluster": cluster,
                "found": False,
                "message": "No memory generated yet. Run: research-hub memory emit --cluster <slug>",
            }
        return {"cluster": cluster, "found": True, **memory.to_dict()}
    except Exception as exc:
        return _tool_error(exc)


def _read_cluster_memory_dispatch(cluster: str, kind: str = "all", min_confidence: str = "low") -> dict:
    if kind == "entities":
        return _memory_entities_impl(cluster)
    if kind == "claims":
        return _memory_claims_impl(cluster, min_confidence=min_confidence)
    if kind == "methods":
        return _memory_methods_impl(cluster)
    if kind == "all":
        return _memory_all_impl(cluster)
    return {
        "error": (
            f"Invalid kind: {kind!r}. Expected one of "
            "['entities', 'claims', 'methods', 'all']."
        )
    }


@mcp.tool()
def read_cluster_memory(cluster: str, kind: str = "all", min_confidence: str = "low") -> dict:
    """Read cluster memory. kind may be entities, claims, methods, or all."""
    return _read_cluster_memory_dispatch(cluster, kind=kind, min_confidence=min_confidence)


@mcp.tool()
def cluster_prisma(cluster: str) -> dict:
    """PRISMA screening-provenance counts for a cluster: identified / deduped /
    screened (included + screened-out, with screened-out broken down by reason)
    / of-which-unverified. Sourced from the append-only screening log written
    during no-LLM-fit-gated ingests (v1.1 P2-3)."""
    try:
        cluster = _validate_mcp_args(cluster=cluster)["cluster"]
        from research_hub.config import get_config
        from research_hub.screening import prisma_counts, read_screening_log

        cfg = get_config()
        records = read_screening_log(cfg, cluster=cluster)
        return {"cluster": cluster, "counts": prisma_counts(records)}
    except Exception as exc:
        return _tool_error(exc)


@_deprecated_mcp_tool()
def list_entities(cluster: str) -> dict:
    """Deprecated alias for read_cluster_memory(kind='entities')."""
    _warn_mcp_deprecated_alias(
        "list_entities",
        "read_cluster_memory(kind='entities')",
    )
    return _read_cluster_memory_dispatch(cluster, kind="entities")


@_deprecated_mcp_tool()
def list_claims(cluster: str, min_confidence: str = "low") -> dict:
    """Deprecated alias for read_cluster_memory(kind='claims')."""
    _warn_mcp_deprecated_alias(
        "list_claims",
        "read_cluster_memory(kind='claims')",
    )
    return _read_cluster_memory_dispatch(
        cluster,
        kind="claims",
        min_confidence=min_confidence,
    )


@_deprecated_mcp_tool()
def list_methods(cluster: str) -> dict:
    """Deprecated alias for read_cluster_memory(kind='methods')."""
    _warn_mcp_deprecated_alias(
        "list_methods",
        "read_cluster_memory(kind='methods')",
    )
    return _read_cluster_memory_dispatch(cluster, kind="methods")


def label_paper(
    slug: str,
    labels: list[str] | None = None,
    add: list[str] | None = None,
    remove: list[str] | None = None,
    fit_score: int | None = None,
    fit_reason: str | None = None,
) -> dict:
    """Set, add, or remove labels on a paper note."""
    try:
        slug = _validate_mcp_args(slug=slug)["slug"]
        from research_hub.config import get_config
        from research_hub.paper import set_labels

        cfg = get_config()
        state = set_labels(
            cfg,
            slug,
            labels=labels,
            add=add,
            remove=remove,
            fit_score=fit_score,
            fit_reason=fit_reason,
        )
        return {
            "ok": True,
            "slug": state.slug,
            "labels": state.labels,
            "fit_score": state.fit_score,
            "fit_reason": state.fit_reason,
            "labeled_at": state.labeled_at,
        }
    except Exception as exc:
        return _tool_error(exc)


def list_papers_by_label(
    cluster_slug: str,
    label: str | None = None,
    label_not: str | None = None,
) -> list[dict] | dict:
    """Return paper states for the cluster, optionally filtered by label."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.paper import list_papers_by_label as _list

        cfg = get_config()
        states = _list(cfg, cluster_slug, label=label, label_not=label_not)
        return [
            {
                "slug": state.slug,
                "cluster_slug": state.cluster_slug,
                "labels": state.labels,
                "fit_score": state.fit_score,
                "fit_reason": state.fit_reason,
                "labeled_at": state.labeled_at,
            }
            for state in states
        ]
    except Exception as exc:
        return _tool_error(exc)


def prune_cluster(
    cluster_slug: str,
    label: str = "deprecated",
    archive: bool = True,
    delete: bool = False,
    dry_run: bool = True,
) -> dict:
    """Archive or delete paper notes in a cluster whose frontmatter carries ``label``.

    Cluster cleanup operation that acts on the label sidecars written
    by ``apply_fit_check_to_labels`` (e.g. ``deprecated``,
    ``off_topic``, ``low_relevance``). Moves matching paper notes to
    the cluster's ``_archive/`` subfolder by default, or deletes them
    outright if ``delete=True``. Pairs with ``apply_fit_check_to_labels``
    as a two-step "decide → act" workflow: that tool labels papers
    based on fit-check sidecars; this tool acts on the labels.

    When to use:
    - After running ``apply_fit_check_to_labels`` (or manually labelling
      papers), you want to physically move the off-topic notes out of
      the active cluster folder.
    - You want to keep an audit trail (default ``archive=True``) so
      the moves are reversible.

    When NOT to use:
    - You want to ADD labels, not act on them; use
      ``apply_fit_check_to_labels`` instead.
    - You want to delete the entire cluster (not just labelled
      papers); use ``research-hub clusters delete`` (CLI) instead.
    - You want to rebind orphans to a different cluster, not archive
      them; use ``cluster_rebind`` instead.

    Args:
        cluster_slug: Cluster whose papers are scanned.
        label: Frontmatter label string to match (e.g. ``"deprecated"``,
            ``"off_topic"``). Papers without this label in their
            frontmatter are skipped. Defaults to ``"deprecated"``.
        archive: When ``True`` (default), move matched papers to
            ``hub/<slug>/_archive/`` rather than deleting them. Set to
            ``False`` only when paired with ``delete=True``.
        delete: When ``True``, permanently delete matched papers
            instead of archiving. Defaults to ``False`` (safer). Has
            no effect when ``archive=True``.
        dry_run: When ``True`` (default), report what WOULD be
            affected without touching the filesystem. Pass ``False``
            to execute the moves/deletes.

    Returns:
        dict with keys:
            - ``mode`` (str): one of ``'dry_run'`` / ``'archive'`` /
              ``'delete'``
            - ``cluster_slug`` (str): echoed input
            - ``label`` (str): echoed label
            - ``would_affect`` (int): count of matching papers (always
              present, including in archive and delete modes)
            - ``moved`` (list): paths of papers moved to archive —
              empty list in ``dry_run`` and ``delete`` modes
            - ``deleted`` (list): paths of papers deleted — empty
              list in ``dry_run`` and ``archive`` modes
            - ``error`` (str, on failure)

    Example:
        >>> prune_cluster("my-topic", label="off_topic", dry_run=True)
        {"mode": "dry_run", "cluster_slug": "my-topic",
         "label": "off_topic", "would_affect": 3,
         "moved": [], "deleted": []}
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.paper import prune_cluster as _prune

        cfg = get_config()
        return _prune(
            cfg,
            cluster_slug,
            label=label,
            archive=archive,
            delete=delete,
            dry_run=dry_run,
        )
    except Exception as exc:
        return _tool_error(exc)


def apply_fit_check_to_labels(cluster_slug: str) -> dict:
    """Convert fit-check sidecar decisions into paper labels.
    Persists fit_check_apply decisions before pruning.
    When to use: after accepted and rejected sidecars are written.
    When NOT to use: to score candidates; use ``fit_check_apply`` instead.
    Args: cluster_slug: cluster whose sidecars and notes are used.
    Returns: keys tagged, already, missing, error.
    Example:
        >>> apply_fit_check_to_labels("my-topic")
        {"tagged": ["paper-1"]}
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.paper import apply_fit_check_to_labels as _apply

        cfg = get_config()
        return _apply(cfg, cluster_slug)
    except Exception as exc:
        return _tool_error(exc)


def discover_new(
    cluster_slug: str,
    query: str,
    year_from: int | None = None,
    year_to: int | None = None,
    min_citations: int = 0,
    backends: list[str] | None = None,
    limit: int = 50,
    definition: str | None = None,
    exclude_types: list[str] | None = None,
    exclude_terms: list[str] | None = None,
    min_confidence: float = 0.0,
    rank_by: str = "smart",
    field: str | None = None,
    region: str | None = None,
    from_variants: list[dict] | None = None,
    expand_auto: bool = False,
    expand_from: list[str] | None = None,
    expand_hops: int = 1,
    seed_dois: list[str] | None = None,
    include_existing: bool = False,
) -> dict:
    """Run search + emit fit-check prompt, stashing state for discover_continue."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.discover import discover_new as _discover_new

        cfg = get_config()
        backend_list = tuple(backends) if backends else None
        variants_path = None
        if from_variants is not None:
            variants_path = cfg.research_hub_dir / "discover_variants_input.json"
            variants_path.write_text(
                json.dumps({"variations": from_variants}, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        state, prompt = _discover_new(
            cfg,
            cluster_slug,
            query,
            year_from=year_from,
            year_to=year_to,
            min_citations=min_citations,
            backends=backend_list,
            field=field,
            region=region,
            limit=limit,
            definition=definition,
            exclude_types=tuple(exclude_types or []),
            exclude_terms=tuple(exclude_terms or []),
            min_confidence=min_confidence,
            rank_by=rank_by,
            from_variants=variants_path,
            expand_auto=expand_auto,
            expand_from=tuple(expand_from or []),
            expand_hops=expand_hops,
            seed_dois=tuple(seed_dois or []),
            include_existing=include_existing,
        )
        return {
            "ok": True,
            "stage": state.stage,
            "candidate_count": state.candidate_count,
            "prompt": prompt,
            "variations_used": state.variations_used,
            "expanded_from": state.expanded_from,
            "seed_dois": state.seed_dois,
            "deduped_against_cluster": state.deduped_against_cluster,
        }
    except Exception as exc:
        return _tool_error(exc)


def discover_variants(
    cluster_slug: str,
    query: str,
    count: int = 4,
) -> dict:
    """Emit a query-variation prompt for discovery search.
    Generates alternate discover_new queries.
    When to use: before discovery when the seed query is narrow.
    When NOT to use: to run search; use ``discover_new`` instead.
    Args: cluster_slug: context; query: seed query; count: variant target.
    Returns: keys prompt, target_count, error.
    Example:
        >>> discover_variants("my-topic", "LLM agents", count=4)
        {"target_count": 4, "prompt": "..."}
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.discover import emit_variation_prompt

        cfg = get_config()
        prompt = emit_variation_prompt(cfg, cluster_slug, query, target_count=count)
        return {"prompt": prompt, "target_count": count}
    except Exception as exc:
        return _tool_error(exc)


def discover_continue(
    cluster_slug: str,
    scored: list[dict] | dict,
    threshold: int | None = None,
    auto_threshold: bool = False,
) -> dict:
    """Apply fit-check scores from an AI judge and produce a papers_input.json ready for ingest.

    Second half of the interactive discovery flow. The user runs
    ``discover_new`` first (which emits a search-results stash + a
    scoring prompt), pastes the prompt into an AI of choice, then
    feeds the AI's scored output back through this tool. The scored
    candidates are filtered by ``threshold`` and written to
    ``papers_input.json`` in the cluster's discover-stash directory,
    ready for the standard ingest pipeline (``research-hub auto`` or
    ``research-hub clusters ingest``).

    When to use:
    - You have a JSON list of fit-check scores from an AI judge and
      want to admit only the high-confidence candidates into the
      vault.
    - You're running the two-phase discovery flow because the topic
      boundaries are fuzzy and you want a human / AI in the loop on
      which papers belong.

    When NOT to use:
    - You haven't run ``discover_new`` yet — there's no stash to apply
      scores against. Run ``discover_new`` first.
    - You already have a fully-resolved list of DOIs to ingest; skip
      discovery and call ``add_paper`` per item, or
      ``auto_research_topic`` for the one-shot path.
    - You want to re-score an EXISTING ingested cluster's papers; use
      ``fit_check_emit`` + ``fit_check_apply`` (the post-ingest
      re-scoring path).

    Args:
        cluster_slug: Slug of the cluster whose discover stash will be
            consumed. Must match the slug passed to ``discover_new``.
        scored: Either a flat list of score dicts (each with at least
            ``slug`` + ``score``), or a wrapping dict like
            ``{"scores": [...]}`` — both shapes accepted. Score values
            are 0-5 integers; entries missing a score are treated as
            score 0.
        threshold: Minimum score (inclusive) for admission. Defaults
            to ``None`` — when ``auto_threshold=False`` this falls
            back to the cluster's configured default (typically 4).
        auto_threshold: When ``True``, ignore ``threshold`` and pick a
            cutoff automatically from the score distribution (a
            bimodal gap heuristic). Default ``False`` (use explicit
            ``threshold``).

    Returns:
        dict with keys:
            - ``ok`` (bool): success flag
            - ``stage`` (str): always ``'scored'`` after this step
            - ``accepted_count`` (int): admitted candidates
            - ``rejected_count`` (int): below-threshold candidates
            - ``threshold`` (int): effective threshold used
            - ``papers_input_path`` (str): absolute path to written
              ``papers_input.json``
            - ``error`` (str, on failure)

    Example:
        >>> discover_continue("my-topic", scored=[
        ...     {"slug": "smith2024-foo", "score": 5},
        ...     {"slug": "jones2024-bar", "score": 2},
        ... ], threshold=4)
        {"ok": True, "stage": "scored", "accepted_count": 1,
         "rejected_count": 1, "threshold": 4,
         "papers_input_path": "/.../discover/my-topic/papers_input.json"}
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.discover import discover_continue as _discover_continue

        cfg = get_config()
        state, path = _discover_continue(
            cfg,
            cluster_slug,
            scored,
            threshold=threshold,
            auto_threshold=auto_threshold,
        )
        return {
            "ok": True,
            "stage": state.stage,
            "accepted_count": state.accepted_count,
            "rejected_count": state.rejected_count,
            "threshold": state.threshold,
            "papers_input_path": str(path),
        }
    except Exception as exc:
        return _tool_error(exc)


def discover_status(cluster_slug: str) -> dict:
    """Return current discover state for a cluster."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.discover import discover_status as _discover_status

        cfg = get_config()
        state = _discover_status(cfg, cluster_slug)
        if state is None:
            return {"ok": False, "reason": "no discover state for cluster"}
        return {
            "ok": True,
            "cluster_slug": state.cluster_slug,
            "stage": state.stage,
            "candidate_count": state.candidate_count,
            "accepted_count": state.accepted_count,
            "rejected_count": state.rejected_count,
            "threshold": state.threshold,
            "variations_used": state.variations_used,
            "expanded_from": state.expanded_from,
            "seed_dois": state.seed_dois,
            "deduped_against_cluster": state.deduped_against_cluster,
        }
    except Exception as exc:
        return _tool_error(exc)


def discover_clean(cluster_slug: str) -> dict:
    """Remove the discover stash directory for a cluster."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.discover import discover_clean as _discover_clean

        cfg = get_config()
        removed = _discover_clean(cfg, cluster_slug)
        return {"ok": True, "removed": removed}
    except Exception as exc:
        return _tool_error(exc)


def examples_list() -> list[dict[str, Any]] | dict[str, str]:
    """List bundled example clusters."""
    try:
        from research_hub.examples import list_examples as _list_examples

        return _list_examples()
    except Exception as exc:
        return _tool_error(exc)


def examples_show(name: str) -> dict[str, Any]:
    """Return one bundled example cluster definition.
    Inspects sample JSON before examples_copy.
    When to use: before copying an example such as ``cs_swe``.
    When NOT to use: to list names; use ``examples_list`` instead.
    Args: name: bundled example id, such as ``cs_swe`` or ``bio_protein``.
    Returns: keys name, slug, field, query, definition, year_from, year_to, min_citations, sample_dois, description, error.
    Example:
        >>> examples_show("cs_swe")
        {"slug": "llm-agents-software-engineering"}
    """
    try:
        from research_hub.examples import load_example

        return load_example(name)
    except Exception as exc:
        return _tool_error(exc)


def examples_copy(name: str, cluster_slug: str | None = None) -> dict[str, Any]:
    """Copy an example into the user's cluster registry."""
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.examples import copy_example_as_cluster

        cfg = get_config()
        slug = copy_example_as_cluster(cfg, name, cluster_slug=cluster_slug)
        return {"ok": True, "slug": slug}
    except Exception as exc:
        return _tool_error(exc)


@mcp.tool()
def download_artifacts(
    cluster_slug: str,
    artifact_type: str = "brief",
    headless: bool = True,
) -> dict:
    """Download a generated NotebookLM briefing back to the vault.

    Opens the cluster's NotebookLM notebook using the saved local
    session, extracts the latest briefing summary text, and saves it under
    `<vault>/.research_hub/artifacts/<cluster_slug>/brief-<UTC>.txt`.
    The cluster's `nlm_cache.json` entry is updated with the new path.

    Args:
        cluster_slug: The cluster identifier.
        artifact_type: Only "brief" is supported in v0.9.0; audio,
            mind-map, and video downloads land in v0.9.1.
        headless: If True (default), drive Chrome headlessly so this
            tool can run inside an MCP server with no display.

    Returns:
        dict with status, path, char_count, notebook_name, and titles.
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.clusters import ClusterRegistry
        from research_hub.notebooklm.upload import download_briefing_for_cluster

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        cluster = registry.get(cluster_slug)
        if cluster is None:
            return {"status": "error", "error": f"Cluster not found: {cluster_slug}"}
        if artifact_type != "brief":
            return {
                "status": "error",
                "error": f"Only artifact_type='brief' is supported in v0.9.0 (got {artifact_type!r}).",
            }
        report = download_briefing_for_cluster(cluster, cfg, headless=headless)
        return {
            "status": "ok",
            "path": str(report.artifact_path),
            "notebook_name": report.notebook_name,
            "char_count": report.char_count,
            "titles": report.titles,
        }
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


# Lowered 100_000 → 12_000 (P1-5a): a single ask_cluster(mode='briefing') was the
# most under-budgeted MCP surface (~25K tokens of already-summarized text).
# Truncation flags already existed; only the default was wrong. A caller that
# genuinely needs the full briefing passes an explicit larger max_chars.
_BRIEFING_MAX_CHARS = 12_000


def _project_briefing_section(text: str, section: str) -> str:
    """Return only the markdown section whose header CONTAINS ``section``
    (case-insensitive), from that header to the next same-or-higher header.
    Returns the full text unchanged when no header matches (graceful)."""
    if not section:
        return text
    lines = text.splitlines()
    header_re = re.compile(r"^(#{1,6})\s+(.*)$")
    start = None
    start_level = 0
    for i, line in enumerate(lines):
        m = header_re.match(line)
        if m and section.lower() in m.group(2).lower():
            start, start_level = i, len(m.group(1))
            break
    if start is None:
        return text
    end = len(lines)
    for j in range(start + 1, len(lines)):
        m = header_re.match(lines[j])
        if m and len(m.group(1)) <= start_level:
            end = j
            break
    return "\n".join(lines[start:end])


def _read_briefing_impl(
    cluster_slug: str, max_chars: int = _BRIEFING_MAX_CHARS, section: str = ""
) -> dict:
    """Return the most recently downloaded briefing text for a cluster.

    Reads the latest `brief-*.txt` from
    `<vault>/.research_hub/artifacts/<cluster_slug>/`. If no briefing
    has been downloaded yet, the response includes a remedy hint to
    call `download_artifacts` first. Use this tool when an AI agent
    needs to summarize, translate, or quote the briefing without
    re-running NotebookLM.

    Args:
        cluster_slug: The cluster identifier.
        max_chars: Truncate the returned text to this many characters
            so an unbounded briefing cannot blow up the agent context
            window. Default 100_000.

    Returns:
        dict with status and either `text` or `error`. When the briefing
        exceeds ``max_chars`` the response also carries `truncated=True`
        and the original `full_chars` count.
    """
    try:
        cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
        from research_hub.config import get_config
        from research_hub.clusters import ClusterRegistry
        from research_hub.notebooklm.upload import read_latest_briefing

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        cluster = registry.get(cluster_slug)
        if cluster is None:
            return {"status": "error", "error": f"Cluster not found: {cluster_slug}"}
        try:
            text = read_latest_briefing(cluster, cfg)
        except FileNotFoundError as exc:
            return {
                "status": "error",
                "error": str(exc),
                "remedy": f"Call download_artifacts(cluster_slug='{cluster_slug}') first.",
            }
        if section:
            text = _project_briefing_section(text, section)
        full_chars = len(text)
        if full_chars > max_chars:
            return {
                "status": "ok",
                "cluster_slug": cluster_slug,
                "text": text[:max_chars],
                "truncated": True,
                "full_chars": full_chars,
            }
        return {"status": "ok", "cluster_slug": cluster_slug, "text": text}
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@_deprecated_mcp_tool()
def read_briefing(cluster_slug: str, max_chars: int = _BRIEFING_MAX_CHARS) -> dict:
    """Deprecated alias for ask_cluster(source='notebooklm', mode='briefing')."""
    _warn_mcp_deprecated_alias(
        "read_briefing",
        "ask_cluster(source='notebooklm', mode='briefing')",
    )
    return _ask_cluster_dispatch(
        cluster=cluster_slug,
        source="notebooklm",
        mode="briefing",
        max_chars=max_chars,
    )


@mcp.tool()
def generate_dashboard() -> dict[str, str]:
    """Generate a personal HTML dashboard for the vault.

    Returns the path to the generated file. Open it in a browser to
    see cluster overview, paper counts, reading status breakdown, and
    NotebookLM links.
    """
    try:
        from research_hub.dashboard import generate_dashboard as _generate

        path = _generate(open_browser=False)
        return {"status": "ok", "path": str(path)}
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def propose_research_setup(topic: str) -> dict:
    """Propose names for a new research collection without creating anything.

    Use this BEFORE creating clusters/collections/notebooks. Show the
    suggestions to the user and ask them to confirm or override each
    name. Only after the user agrees should you call the create tools.

    Args:
        topic: The research topic in any language (e.g.,
               "AI agents in geopolitics" or "LLM 在地緣政治的應用")

    Returns:
        dict with proposed cluster_slug, cluster_name,
        zotero_collection_name, notebooklm_notebook_name,
        obsidian_folder, plus a `prompt_user` instruction string.
    """
    import re
    import unicodedata

    cleaned = unicodedata.normalize("NFKC", topic.strip())
    ascii_only = cleaned.encode("ascii", "ignore").decode("ascii")
    slug_source = ascii_only if ascii_only.strip() else cleaned
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", slug_source.lower()).strip("-")[:60]
    if not slug:
        slug = "untitled-cluster"

    title_case = " ".join(w.capitalize() for w in slug.split("-") if len(w) > 1)
    if not title_case:
        title_case = topic[:60]

    return {
        "topic": topic,
        "suggestions": {
            "cluster_slug": slug,
            "cluster_name": title_case,
            "zotero_collection_name": title_case,
            "notebooklm_notebook_name": title_case,
            "obsidian_folder": f"raw/{slug}/",
        },
        "prompt_user": (
            "I propose the names above. Please confirm or suggest "
            "alternatives for any of: cluster_slug, cluster_name, "
            "zotero_collection_name, notebooklm_notebook_name. "
            "I will only create them after you approve."
        ),
        "next_steps": [
            "Show the user the suggestions table",
            "Ask which they want to keep or change",
            "After user confirms, call clusters_new + bind_cluster + (optionally) create_zotero_collection",
        ],
    }


def list_quarantine(cluster_slug: str = "") -> dict[str, Any]:
    """List candidates the fit-check gate quarantined (rejected as off-topic).

    Use when: an auto_research_topic run ingested fewer papers than expected, or
    returned 0 with a 'quarantine list' hint -- this shows WHY candidates were
    rejected so you can restore false-positives with restore_quarantine. Pass
    cluster_slug to scope to one cluster, or omit for all.
    Returns {ok, count, quarantined:[{cluster, slug, layer, reason, date}]}.
    """
    try:
        from research_hub.authenticity import list_quarantine as _list_q
        from research_hub.config import get_config
        rows = _list_q(get_config(), cluster=cluster_slug or None)
        return {"ok": True, "count": len(rows), "quarantined": rows}
    except Exception as exc:
        return _entrypoint_tool_error(exc, cluster_slug or None)


def show_quarantine(slug: str, cluster_slug: str = "") -> dict[str, Any]:
    """Show the full quarantine record for ONE rejected candidate (reason,
    fit-check detail, raw candidate metadata).

    Use when: list_quarantine shows a candidate you suspect was wrongly rejected
    and you want detail before restoring. Pass cluster_slug to disambiguate when
    the same slug exists in multiple clusters.
    Returns the quarantine payload, or {ok:false, error}.
    """
    try:
        from research_hub.authenticity import show_quarantine as _show_q
        from research_hub.config import get_config
        return {"ok": True, **_show_q(get_config(), slug, cluster=cluster_slug or None)}
    except FileNotFoundError as exc:
        # backend raises FileNotFoundError for an unknown slug too; don't let
        # _entrypoint_tool_error mislabel that as "vault not initialized".
        if "quarantined candidate" in str(exc):
            return {"ok": False, "error": str(exc),
                    "hint": "Run list_quarantine to see available slugs."}
        return _entrypoint_tool_error(exc, cluster_slug or None)
    except Exception as exc:
        return _entrypoint_tool_error(exc, cluster_slug or None)


def restore_quarantine(slug: str, cluster_slug: str) -> dict[str, Any]:
    """Restore a quarantined candidate back into the ingest queue (un-reject a
    false-positive): re-adds it to papers_input.json and removes the quarantine
    record. Re-run auto/ingest to actually ingest it. cluster_slug is required.
    Returns {ok, cluster, slug, papers_input}.
    """
    try:
        from research_hub.authenticity import restore_quarantine as _restore_q
        from research_hub.config import get_config
        return {"ok": True, **_restore_q(get_config(), slug, cluster_slug)}
    except FileNotFoundError as exc:
        if "quarantined candidate" in str(exc):
            return {"ok": False, "error": str(exc),
                    "hint": "Run list_quarantine to see available slugs."}
        return _entrypoint_tool_error(exc, cluster_slug or None)
    except Exception as exc:
        return _entrypoint_tool_error(exc, cluster_slug or None)


class _StdioProtocolGuard:
    """Redirect accidental print() writes away from MCP JSON-RPC stdout.

    ``mcp.server.stdio.stdio_server`` binds directly to ``sys.stdout.buffer``,
    so exposing the original underlying binary ``.buffer`` keeps the JSON-RPC
    pipe pure while routing stray Python ``print(...)`` text to ``sys.stderr``.
    """

    def __init__(self, proto_stdout: Any, err_stream: Any) -> None:
        self._proto = proto_stdout
        self._err = err_stream

    @property
    def buffer(self) -> Any:
        return self._proto.buffer

    @property
    def encoding(self) -> str:
        return getattr(self._proto, "encoding", "utf-8")

    @property
    def errors(self) -> str | None:
        return getattr(self._proto, "errors", "strict")

    @property
    def closed(self) -> bool:
        return bool(getattr(self._err, "closed", False))

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        # Never expose proto stdout fd 1 to subprocesses; bind stderr or reject.
        if hasattr(self._err, "fileno"):
            try:
                return int(self._err.fileno())
            except (io.UnsupportedOperation, AttributeError, OSError):
                pass
        raise io.UnsupportedOperation("MCP stdout guard does not expose fd 1")

    def write(self, data: str) -> int:
        return self._err.write(data)

    def writelines(self, lines: Any) -> None:
        self._err.writelines(lines)

    def flush(self) -> None:
        self._err.flush()

    def reconfigure(self, *args: Any, **kwargs: Any) -> None:
        return None


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _build_mcp_arg_parser(
    *,
    default_transport: str = "stdio",
    default_host: str = "127.0.0.1",
    default_port: int = 8765,
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="research-hub-mcp",
        description="Start the research-hub MCP server.",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="Optional workspace root directory (sets RESEARCH_HUB_WORKSPACE_ROOT)",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default=default_transport,
        help="MCP transport (default: stdio)",
    )
    parser.add_argument(
        "--host",
        default=default_host,
        help="Loopback bind host for HTTP transports (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=default_port,
        help="Bind port for HTTP transports (default: 8765)",
    )
    return parser


def _invoked_as_mcp_cli() -> bool:
    if not sys.argv:
        return False
    return Path(sys.argv[0]).name.lower().startswith("research-hub-mcp")


def _validate_mcp_workspace_root_arg(raw_root: str) -> str:
    """Validate --root CLI arg: non-empty, no symlink/reparse ancestors, existing directory."""
    from research_hub.run_provenance import _has_any_linked_ancestor

    cleaned = str(raw_root).strip()
    if not cleaned:
        raise ValueError("--root must be a non-empty path")
    raw_path = Path(cleaned).expanduser()
    original = raw_path.absolute()
    if _has_any_linked_ancestor(raw_path) or _has_any_linked_ancestor(original):
        raise ValueError(f"--root must not be or traverse a symlink or reparse point: {cleaned}")
    if original.is_symlink() or (
        original.exists()
        and getattr(original.lstat(), "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    ):
        raise ValueError(f"--root must not be a symlink or reparse point: {cleaned}")
    resolved = original.resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise ValueError(f"--root must be an existing directory: {cleaned}")
    return str(resolved)


def _resolve_mcp_workspace_root(root: str) -> str:
    if isinstance(root, str) and root.strip():
        return root
    env_root = os.environ.get("RESEARCH_HUB_WORKSPACE_ROOT", "").strip()
    if env_root:
        return env_root
    from research_hub.workspace.core import WorkspaceError

    raise WorkspaceError(
        "Workspace root is required (pass root or start server with --root / RESEARCH_HUB_WORKSPACE_ROOT)",
        "invalid_request",
    )


def _call_mcp_workspace(
    root: str,
    resource: str,
    operation: str,
    data: dict[str, Any] | None = None,
    *,
    background: bool = False,
) -> dict:
    from research_hub.workspace.core import WorkspaceError
    from research_hub.workspace.service import call_workspace

    try:
        resolved_root = _resolve_mcp_workspace_root(root)
    except WorkspaceError as exc:
        return {"ok": False, "error": str(exc), "code": exc.code}
    return call_workspace(resolved_root, resource, operation, data, background=background)


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: str = "stdio",
    host: str = "127.0.0.1",
    port: int = 8765,
) -> None:
    """Entry point for ``research-hub serve`` and ``research-hub-mcp``."""
    if argv is not None or _invoked_as_mcp_cli():
        parser = _build_mcp_arg_parser(
            default_transport=transport,
            default_host=host,
            default_port=port,
        )
        raw_argv = list(sys.argv[1:] if argv is None else argv)
        args = parser.parse_args(raw_argv)
        if args.root is not None:
            try:
                validated_root = _validate_mcp_workspace_root_arg(str(args.root))
            except ValueError as exc:
                parser.error(str(exc))
            os.environ["RESEARCH_HUB_WORKSPACE_ROOT"] = validated_root
        transport = args.transport
        host = args.host
        port = args.port

    if FastMCP is None:
        print("MCP server requires fastmcp. Install with:", file=sys.stderr)
        print("  pip install research-hub-pipeline[mcp]", file=sys.stderr)
        raise SystemExit(1)
    if transport == "stdio":
        orig_stdout = sys.stdout
        if hasattr(orig_stdout, "buffer") and not isinstance(orig_stdout, _StdioProtocolGuard):
            sys.stdout = _StdioProtocolGuard(orig_stdout, sys.stderr)  # type: ignore[assignment]
        try:
            mcp.run(transport="stdio")
        finally:
            sys.stdout = orig_stdout
    else:
        if host not in _LOOPBACK_HOSTS:
            raise ValueError(
                f"MCP HTTP transport is loopback-only for local client safety; got host={host!r}"
            )
        mcp.run(transport=transport, host=host, port=port)


mcp.tool()(search_papers)
mcp.tool()(enrich_candidates)
mcp.tool()(verify_paper)
mcp.tool()(source_fetch)
mcp.tool()(source_validate)
mcp.tool()(suggest_integration)
mcp.tool()(list_clusters)
mcp.tool()(show_cluster)
mcp.tool()(export_citation)
mcp.tool()(get_references)
mcp.tool()(get_citations)
mcp.tool()(run_doctor)
mcp.tool()(get_config_info)
mcp.tool()(remove_paper)
mcp.tool()(mark_paper)
mcp.tool()(move_paper)
mcp.tool()(search_vault)
mcp.tool()(merge_clusters)
mcp.tool()(split_cluster)
mcp.tool()(get_topic_digest)
mcp.tool()(write_topic_overview)
mcp.tool()(read_topic_overview)
mcp.tool()(propose_subtopics)
mcp.tool()(emit_assignment_prompt)
mcp.tool()(apply_subtopic_assignments)
mcp.tool()(build_topic_notes)
mcp.tool()(list_topic_notes)
mcp.tool()(fit_check_prompt)
mcp.tool()(fit_check_apply)
mcp.tool()(fit_check_audit)
mcp.tool()(fit_check_drift)
mcp.tool()(autofill_emit)
mcp.tool()(autofill_apply)
mcp.tool()(label_paper)
mcp.tool()(list_papers_by_label)
mcp.tool()(prune_cluster)
mcp.tool()(apply_fit_check_to_labels)
mcp.tool()(discover_new)
mcp.tool()(discover_variants)
mcp.tool()(discover_continue)
mcp.tool()(discover_status)
mcp.tool()(discover_clean)
mcp.tool()(examples_list)
mcp.tool()(examples_show)
mcp.tool()(examples_copy)
mcp.tool()(list_quarantine)
mcp.tool()(show_quarantine)
mcp.tool()(restore_quarantine)


# v0.31 Track D: NotebookLM round-trip exposed via MCP.


@mcp.tool()
def notebooklm_bundle(cluster_slug: str, download_pdfs: bool = False) -> dict[str, Any]:
    """Build a NotebookLM upload bundle for a cluster."""
    cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
    try:
        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config
        from research_hub.notebooklm.bundle import bundle_cluster

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        cluster = registry.get(cluster_slug)
        if cluster is None:
            return {"status": "error", "error": f"Cluster not found: {cluster_slug}"}

        report = bundle_cluster(cluster, cfg, download_pdfs=download_pdfs)
        return {
            "status": "ok",
            "cluster_slug": cluster_slug,
            "bundle_dir": str(report.bundle_dir),
            "paper_count": len(report.entries),
            "pdf_count": report.pdf_count,
            "url_count": report.url_count,
            "skip_count": report.skip_count,
            "created_at": report.created_at,
        }
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def notebooklm_upload(
    cluster_slug: str,
    dry_run: bool = False,
    headless: bool = True,
    create_if_missing: bool = True,
) -> dict[str, Any]:
    """Upload the latest cluster bundle to NotebookLM using the saved session."""
    cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
    try:
        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config
        from research_hub.notebooklm.upload import upload_cluster

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        cluster = registry.get(cluster_slug)
        if cluster is None:
            return {"status": "error", "error": f"Cluster not found: {cluster_slug}"}

        report = upload_cluster(
            cluster,
            cfg,
            dry_run=dry_run,
            headless=headless,
            create_if_missing=create_if_missing,
        )
        return {
            "status": "ok",
            "cluster_slug": cluster_slug,
            "dry_run": dry_run,
            "notebook_name": report.notebook_name,
            "notebook_url": report.notebook_url,
            "notebook_id": report.notebook_id,
            "uploaded_count": report.success_count,
            "failed_count": report.fail_count,
            "skipped_already_uploaded": report.skipped_already_uploaded,
            "uploads": [asdict(item) for item in report.uploaded],
            "errors": list(report.errors),
        }
    except ImportError:  # pragma: no cover
        return {
            "status": "error",
            "error": "Playwright support is not installed. Run: pip install 'research-hub-pipeline[playwright]'",
        }
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def notebooklm_generate(
    cluster_slug: str,
    artifact_type: str = "brief",
    headless: bool = True,
) -> dict[str, Any]:
    """Trigger NotebookLM artifact generation for a cluster notebook."""
    cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
    valid_types = {"brief", "audio", "mind-map", "video", "all"}
    if artifact_type not in valid_types:
        return {
            "status": "error",
            "error": f"Invalid artifact_type: {artifact_type!r}. Expected one of {sorted(valid_types)}",
        }
    try:
        from datetime import datetime, timezone

        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config
        from research_hub.notebooklm.upload import generate_artifact

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        cluster = registry.get(cluster_slug)
        if cluster is None:
            return {"status": "error", "error": f"Cluster not found: {cluster_slug}"}

        if artifact_type == "all":
            kinds = ["brief", "audio", "mind_map", "video"]
        elif artifact_type == "mind-map":
            kinds = ["mind_map"]
        else:
            kinds = [artifact_type]

        artifacts: dict[str, str] = {}
        for kind in kinds:
            artifacts[kind] = generate_artifact(cluster, cfg, kind=kind, headless=headless)

        return {
            "status": "ok",
            "cluster_slug": cluster_slug,
            "artifact_type": artifact_type,
            "artifacts": artifacts,
            "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    except ImportError:  # pragma: no cover
        return {
            "status": "error",
            "error": "Playwright support is not installed. Run: pip install 'research-hub-pipeline[playwright]'",
        }
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def notebooklm_download(
    cluster_slug: str,
    artifact_type: str = "brief",
    headless: bool = True,
) -> dict[str, Any]:
    """Download the latest NotebookLM briefing artifact into the vault."""
    cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]
    if artifact_type != "brief":
        return {
            "status": "error",
            "error": f"Only artifact_type='brief' is supported (got {artifact_type!r}).",
        }
    try:
        from research_hub.clusters import ClusterRegistry
        from research_hub.config import get_config
        from research_hub.notebooklm.upload import download_briefing_for_cluster

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        cluster = registry.get(cluster_slug)
        if cluster is None:
            return {"status": "error", "error": f"Cluster not found: {cluster_slug}"}

        report = download_briefing_for_cluster(cluster, cfg, headless=headless)
        return {
            "status": "ok",
            "cluster_slug": cluster_slug,
            "artifact_type": artifact_type,
            "artifact_path": str(report.artifact_path),
            "char_count": report.char_count,
            "notebook_name": report.notebook_name,
            "titles": report.titles,
        }
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def _ask_cluster_notebooklm_impl(
    cluster: str,
    question: str,
    headless: bool = True,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Ask an ad-hoc question against a cluster's NotebookLM notebook."""
    cluster = _validate_mcp_args(cluster=cluster)["cluster"]
    try:
        from research_hub.clusters import ClusterRegistry
        from research_hub.notebooklm.ask import ask_cluster_notebook

        cfg = get_config()
        registry = ClusterRegistry(cfg.clusters_file)
        cluster_obj = registry.get(cluster)
        if cluster_obj is None:
            return {
                "ok": False,
                "answer": "",
                "artifact_path": "",
                "latency_seconds": 0.0,
                "hint": "Run: research-hub clusters list",
            }
        result = ask_cluster_notebook(
            cluster_obj,
            cfg,
            question=question,
            headless=headless,
            timeout_sec=timeout_sec,
        )
        payload = {
            "ok": result.ok,
            "answer": result.answer,
            "artifact_path": str(result.artifact_path) if result.artifact_path else "",
            "latency_seconds": result.latency_seconds,
        }
        if not result.ok:
            payload["hint"] = result.error
        return payload
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@_deprecated_mcp_tool()
def ask_cluster_notebooklm(
    cluster: str,
    question: str,
    headless: bool = True,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Deprecated alias for ask_cluster(source='notebooklm')."""
    _warn_mcp_deprecated_alias(
        "ask_cluster_notebooklm",
        "ask_cluster(source='notebooklm')",
    )
    return _ask_cluster_dispatch(
        cluster=cluster,
        question=question,
        source="notebooklm",
        headless=headless,
        timeout_sec=timeout_sec,
    )


# ---------------------------------------------------------------------------
# v0.33 Task-level workflow wrappers (Codex Phase 3)
# ---------------------------------------------------------------------------


def _ask_cluster_local_impl(
    cluster_slug: str,
    question: str | None = None,
    detail: str = "gist",
) -> dict:
    """Answer a natural-language question about a cluster (crystal with digest fallback).

    Task-level wrapper for the common read path. Replaces the 3-call sequence
    list_crystals → read_crystal → (optional search_vault) with 1 call that
    fuzzy-matches the question against crystal questions and falls back to
    topic digest if no crystal matches.
    """
    try:
        from research_hub.workflows import ask_cluster as _impl
        cfg = get_config()
        result = _impl(cfg, cluster_slug, question=question, detail=detail)
        if isinstance(result, dict) and result.get("ok") is False and "hint" not in result:
            message = str(result.get("error", ""))
            if "unknown cluster" in message or "cluster not found" in message:
                return _entrypoint_tool_error(KeyError(cluster_slug), cluster_slug)
            if "not initialized" in message or "No such file" in message:
                return _entrypoint_tool_error(FileNotFoundError(message), cluster_slug)
            return {
                "ok": False,
                "error": message,
                "hint": "Check vault state with: research-hub doctor",
            }
        return result
    except Exception as exc:  # pragma: no cover
        return _entrypoint_tool_error(exc, cluster_slug)


def _brief_cluster_impl(cluster_slug: str, force_regenerate: bool = False) -> dict:
    """Full NotebookLM round-trip: bundle -> upload -> generate -> download -> preview.

    Degrades gracefully if Playwright not installed (returns partial result).
    """
    try:
        from research_hub.workflows import brief_cluster as _impl
        cfg = require_config()
        return _impl(cfg, cluster_slug, force_regenerate=force_regenerate)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


def _ask_cluster_dispatch(
    cluster: str | None = None,
    question: str | None = None,
    source: str = "local",
    detail: str = "gist",
    headless: bool = True,
    timeout_sec: int = 120,
    max_chars: int = _BRIEFING_MAX_CHARS,
    force_regenerate: bool = False,
    mode: str = "ask",
    cluster_slug: str | None = None,
    section: str = "",
) -> dict:
    target_cluster = cluster or cluster_slug
    if not target_cluster:
        return {"error": "cluster is required"}
    if source == "local":
        return _ask_cluster_local_impl(target_cluster, question=question, detail=detail)
    if source == "notebooklm":
        if mode == "brief":
            return _brief_cluster_impl(target_cluster, force_regenerate=force_regenerate)
        if mode == "briefing":
            return _read_briefing_impl(target_cluster, max_chars=max_chars, section=section)
        if question:
            return _ask_cluster_notebooklm_impl(
                target_cluster,
                question=question,
                headless=headless,
                timeout_sec=timeout_sec,
            )
        return _read_briefing_impl(target_cluster, max_chars=max_chars, section=section)
    return {"error": "source must be 'local' or 'notebooklm'"}


@mcp.tool()
def ask_cluster(
    cluster: str | None = None,
    question: str | None = None,
    source: str = "local",
    detail: str = "gist",
    headless: bool = True,
    timeout_sec: int = 120,
    max_chars: int = _BRIEFING_MAX_CHARS,
    force_regenerate: bool = False,
    mode: str = "ask",
    cluster_slug: str | None = None,
    section: str = "",
) -> dict:
    """Answer a question about one cluster, dispatching to the source named by ``source`` / ``mode``.

    Single entrypoint for all cluster-question workflows. Replaces the
    deprecated aliases ``ask_cluster_notebooklm`` / ``read_briefing`` /
    ``brief_cluster`` (gated behind
    ``RESEARCH_HUB_MCP_INCLUDE_DEPRECATED=1``, removed in v2.0.0).
    Routes the question through three internal paths:
    ``source='local'`` answers from cached crystals + memory only;
    ``source='notebooklm', mode='ask'`` opens NotebookLM via Playwright
    and asks live; ``source='notebooklm', mode='briefing'`` returns the
    last downloaded NotebookLM briefing markdown; ``source='notebooklm',
    mode='brief'`` runs the full bundle-upload-generate-download
    round-trip to refresh the briefing artifact.

    When to use:
    - User asks a natural-language question about one cluster and you
      want the cheapest, fastest answer first (``source='local'``).
    - User asks an ad-hoc question that requires fresh paper content
      retrieval (``source='notebooklm', mode='ask'``).
    - User wants to read the existing brief text (``mode='briefing'``).
    - User asks to regenerate the brief (``mode='brief'`` with
      ``force_regenerate=True``).

    When NOT to use:
    - You want one specific crystal answer by slug; use
      ``read_crystal`` instead — it skips dispatch overhead.
    - You want to search across multiple clusters; use
      ``web_search`` or ``search_papers`` instead.
    - You want to inspect cluster memory directly (entities / claims /
      methods); use ``read_cluster_memory``.

    Args:
        cluster: Cluster slug to ask. One of ``cluster`` or
            ``cluster_slug`` must be set; ``cluster_slug`` is a
            backwards-compat alias accepted for legacy clients.
        question: Natural-language question. May be ``None`` only when
            ``mode='briefing'`` or ``mode='brief'`` (where the action
            is read/regenerate, not Q&A).
        source: ``'local'`` (default) for cached crystals + memory, or
            ``'notebooklm'`` for the Playwright-driven NotebookLM
            backend. NotebookLM paths require a logged-in browser
            session — run ``research-hub notebooklm login`` once.
        detail: Response verbosity. One of ``'gist'`` (default, ~100
            words) / ``'standard'`` / ``'detailed'``. Only honoured by
            local + briefing modes.
        headless: For ``source='notebooklm'``, whether to run the
            browser headless. Default ``True``; set ``False`` if you
            need to debug a Google auth challenge.
        timeout_sec: Max seconds to wait for NotebookLM. Default 120.
            Increase to 240+ for large clusters.
        max_chars: For ``mode='briefing'``, truncate the briefing text
            after this many chars. Default value comes from the
            module-level ``_BRIEFING_MAX_CHARS``.
        force_regenerate: For ``mode='brief'``, force the full round
            trip even if a recent briefing exists. Default ``False``
            (use cached briefing when available).
        mode: NotebookLM sub-action. One of ``'ask'`` (default; live
            Q&A), ``'briefing'`` (return existing brief markdown), or
            ``'brief'`` (full bundle → upload → generate → download).
            Ignored when ``source='local'``.
        cluster_slug: Backwards-compat alias for ``cluster``. Prefer
            ``cluster``; ``cluster_slug`` exists for parity with the
            deprecated ``ask_cluster_notebooklm`` signature.

    Returns:
        dict shape varies by ``source`` / ``mode``:
            - all paths: ``ok`` (bool), ``source`` (str),
              ``cluster`` (str)
            - local crystal-hit: ``crystal_slug`` (str),
              ``question_matched`` (str), ``match_score`` (float),
              ``answer`` (str), ``evidence`` (list of dicts),
              ``confidence`` (str), ``stale`` (bool),
              ``suggest_regenerate`` (bool), ``detail`` (str),
              ``paper_count`` (int)
            - NotebookLM ask: ``answer`` (str), ``latency_seconds``
              (float), ``artifact_path`` (str, optional)
            - NotebookLM briefing: ``text`` (str), ``truncated``
              (bool), ``full_chars`` (int)
            - NotebookLM brief regenerate: ``status`` (str),
              ``steps_completed`` (list of str), ``warnings`` (list
              of str), brief metadata keys
            - on error: ``error`` (str), ``hint`` (str, optional),
              ``remedy`` (str, optional)

    Example:
        >>> ask_cluster(cluster="my-topic",
        ...             question="What is the main research gap?")
        {"ok": True, "source": "crystal", "answer": "...",
         "confidence": "high", "paper_count": 12}
    """
    return _ask_cluster_dispatch(
        cluster=cluster,
        question=question,
        source=source,
        detail=detail,
        headless=headless,
        timeout_sec=timeout_sec,
        max_chars=max_chars,
        force_regenerate=force_regenerate,
        mode=mode,
        cluster_slug=cluster_slug,
        section=section,
    )


@_deprecated_mcp_tool()
def brief_cluster(cluster_slug: str, force_regenerate: bool = False) -> dict:
    """Deprecated alias for ask_cluster(source='notebooklm', mode='brief')."""
    _warn_mcp_deprecated_alias(
        "brief_cluster",
        "ask_cluster(source='notebooklm', mode='brief')",
    )
    return _ask_cluster_dispatch(
        cluster=cluster_slug,
        source="notebooklm",
        mode="brief",
        force_regenerate=force_regenerate,
    )


@mcp.tool()
def sync_cluster(cluster_slug: str) -> dict:
    """Aggregate maintenance view: staleness + scope drift + vault health + recommendations."""
    try:
        from research_hub.workflows import sync_cluster as _impl
        cfg = require_config()
        return _impl(cfg, cluster_slug)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def compose_brief_draft(
    cluster_slug: str,
    outline: str | None = None,
    max_quotes: int = 10,
) -> dict:
    """Assemble a markdown draft from cluster quotes + overview + crystal TLDRs."""
    try:
        from research_hub.workflows import compose_brief as _impl
        cfg = require_config()
        return _impl(cfg, cluster_slug, outline=outline, max_quotes=max_quotes)
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


@mcp.tool()
def emit_cluster_base(cluster_slug: str, force: bool = False) -> dict[str, Any]:
    """Emit (or refresh) the .base dashboard file for a cluster."""
    try:
        cfg = get_config()
        from research_hub.clusters import ClusterRegistry
        from research_hub.obsidian_bases import write_cluster_base

        registry = ClusterRegistry(cfg.clusters_file)
        cluster = registry.get(cluster_slug)
        if cluster is None:
            return {"ok": False, "error": f"Cluster not found: {cluster_slug}"}

        path, written = write_cluster_base(
            hub_root=Path(cfg.hub),
            cluster_slug=cluster_slug,
            cluster_name=cluster.name,
            obsidian_subfolder=cluster.obsidian_subfolder,
            force=force,
        )
        return {
            "ok": True,
            "path": str(path),
            "bytes": path.stat().st_size if path.exists() else 0,
            "action": "created" if written else "exists",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# v0.47 — Lazy mode MCP tools so AI can drive the whole pipeline in one call.
# Mirrors the v0.46 CLI commands `auto`, `cleanup`, `tidy`.

@mcp.tool()
def auto_research_topic(
    topic: str,
    cluster_slug: str = "",
    cluster_name: str = "",
    max_papers: int = 8,
    field: str = "",
    do_nlm: bool = True,
    do_crystals: bool = False,
    do_cluster_overview: bool = True,
    do_fit_check: bool = True,
    cluster_overview_threshold: int = 0,
    fit_check_threshold: int = 3,
    zotero_batch_size: int = 50,
    llm_cli: str = "",
    dry_run: bool = False,
    append: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """One-shot research pipeline: search + ingest + NotebookLM brief (+ optional crystals).

    Slugifies ``topic`` into a cluster (or reuses ``cluster_slug``), searches
    arXiv + Semantic Scholar, ingests papers into Zotero + Obsidian, then
    bundles + uploads + generates + downloads a NotebookLM brief. With
    ``do_crystals=True`` and a detected supported LLM CLI on PATH,
    also generates and applies the canonical Q&A crystals so the cluster is
    fully ready for ``read_crystal()`` queries.

    Use when: user says "research X for me" or "find papers on X".

    A cluster that already has papers is refused unless ``append=True`` (add
    more) or ``force=True`` (overwrite) -- prevents silently contaminating a
    curated cluster.

    Returns ``{ok, cluster_slug, papers_ingested, notebook_url,
    brief_path, total_duration_sec, error}``.
    """
    try:
        if cluster_slug is not None and cluster_slug != "":
            cluster_slug = _validate_mcp_args(cluster_slug=cluster_slug)["cluster_slug"]

        from research_hub.auto import auto_pipeline

        report = auto_pipeline(
            topic,
            cluster_slug=cluster_slug or None,
            cluster_name=cluster_name or None,
            max_papers=max_papers,
            field=field or None,
            do_nlm=do_nlm,
            do_crystals=do_crystals,
            do_cluster_overview=do_cluster_overview,
            cluster_overview_threshold=cluster_overview_threshold,
            do_fit_check=do_fit_check,
            fit_check_threshold=fit_check_threshold,
            zotero_batch_size=zotero_batch_size,
            llm_cli=llm_cli or None,
            dry_run=dry_run,
            append=append,
            force=force,
            print_progress=False,
        )
        return {
            "ok": report.ok,
            "cluster_slug": report.cluster_slug,
            "cluster_created": report.cluster_created,
            "papers_ingested": report.papers_ingested,
            "nlm_uploaded": report.nlm_uploaded,
            "nlm_warnings": getattr(report, "nlm_warnings", []),
            "nlm_deferred": getattr(report, "nlm_deferred", False),
            "nlm_error": getattr(report, "nlm_error", ""),
            "notebook_url": report.notebook_url,
            "brief_path": str(report.brief_path) if report.brief_path else None,
            "total_duration_sec": report.total_duration_sec,
            "steps": [{"name": s.name, "ok": s.ok, "detail": s.detail} for s in report.steps],
            # PR-B: surface report.error unconditionally. Path B keeps
            # report.ok=True on an all-quarantined run (the safety gate
            # working) but sets report.error with the quarantine hint;
            # gating on `not report.ok` hid that from MCP agent callers,
            # who would see {ok:true, papers_ingested:0, error:""} —
            # indistinguishable from a clean 0-result. report.error is ""
            # on genuinely clean runs, so this is safe.
            "error": report.error,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def plan_research_workflow(user_intent: str) -> dict[str, Any]:
    """Convert a freeform user intent into a structured research plan.

    **Call this BEFORE auto_research_topic when the user's request is vague,
    ambitious, or could collide with an existing cluster.** Returns a
    suggested topic + search depth + NLM/crystals choices + clarifying
    questions for you to confirm with the user.

    Use when the user says things like:
      "I want to learn about X"
      "research X for my dissertation"
      "find recent papers on X"
      "ingest X but skip NotebookLM"

    The plan includes:
      - intent_summary: rephrased one-line restatement (confirm with user)
      - suggested_topic / cluster_slug
      - suggested_max_papers (auto-tuned: 25 for thesis, 8 default, etc.)
      - suggested_do_nlm / do_crystals (with detected CLI awareness)
      - existing_cluster_match: warns if a similar cluster already exists
      - clarifying_questions: ask these BEFORE calling auto_research_topic
      - next_call: ready-to-execute auto_research_topic args after confirmation
      - estimated_duration_sec: rough time estimate

    After presenting the plan + getting user confirmation, call
    auto_research_topic with the plan's suggested args.
    """
    try:
        from research_hub.config import get_config
        from research_hub.planner import plan_to_dict, plan_workflow

        try:
            cfg = get_config()
        except Exception:
            cfg = None  # plan still works without cfg, just no collision check
        plan = plan_workflow(user_intent, cfg=cfg)
        return {"ok": True, **plan_to_dict(plan)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _mcp_workflow_root() -> Path:
    """Return the server-controlled root for all MCP workflow file access."""

    configured = os.environ.get("RESEARCH_HUB_WORKFLOW_ROOT")
    return Path(configured).expanduser().resolve() if configured else Path.cwd().resolve()


def _mcp_workflow_project_root(project_root: str) -> Path:
    candidate = Path(project_root).expanduser().resolve()
    if not candidate.is_relative_to(_mcp_workflow_root()):
        raise ValidationError("MCP workflow project_root must remain inside RESEARCH_HUB_WORKFLOW_ROOT")
    return candidate


def _mcp_workflow_aux_path(path: str | None) -> str | None:
    if path is None:
        return None
    candidate = Path(path).expanduser().resolve()
    if not candidate.is_relative_to(_mcp_workflow_root()):
        raise ValidationError("MCP workflow policy and checkpoint paths must remain inside RESEARCH_HUB_WORKFLOW_ROOT")
    return str(candidate)


_MCP_PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def _mcp_workflow_state_path(state_path: str, *, project_root: str | None = None) -> str:
    """Restrict MCP workflow access to standalone `.research/` or Workspace project paths."""
    candidate = Path(state_path).expanduser().resolve()
    is_standalone = (
        candidate.name in {"workflow_state.yml", "workflow_state.yaml"}
        and candidate.parent.name == ".research"
    )
    is_workspace_project = (
        candidate.name == "workflow_state.yml"
        and bool(_MCP_PROJECT_ID_RE.fullmatch(candidate.parent.name))
        and candidate.parent.parent.name == "projects"
        and candidate.parent.parent.parent.name == ".research"
    )
    if not (is_standalone or is_workspace_project):
        raise ValidationError(
            "MCP workflow state must be named workflow_state.yml under a .research directory "
            "or .research/projects/<project_id>/workflow_state.yml"
        )
    trusted_root = _mcp_workflow_root()
    implied_project_root = (
        candidate.parent.parent
        if is_standalone
        else candidate.parent.parent.parent.parent
    )
    if not candidate.is_relative_to(trusted_root) or not implied_project_root.is_relative_to(trusted_root):
        raise ValidationError("MCP workflow state and project root must remain inside RESEARCH_HUB_WORKFLOW_ROOT")
    if project_root is not None:
        allowed_root = _mcp_workflow_project_root(project_root) / ".research"
        if not candidate.is_relative_to(allowed_root):
            raise ValidationError("MCP workflow state must remain inside project_root/.research")
    return str(candidate)


@mcp.tool()
def workflow_initialize(
    project_root: str,
    workflow_id: str | None = None,
    state_path: str | None = None,
    policy_path: str | None = None,
    checkpoint_ref: str | None = None,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Initialize deterministic workflow state 1.1; performs no external writes."""
    try:
        from research_hub.workflow_runtime import initialize_workflow

        safe_project_root = _mcp_workflow_project_root(project_root)
        resolved_workflow_id = workflow_id
        resolved_state_path = state_path
        if project_id is not None:
            if not _MCP_PROJECT_ID_RE.fullmatch(project_id):
                raise ValidationError("project_id must be 1-63 lowercase letters, digits or hyphens")
            expected_nested = (
                safe_project_root / ".research" / "projects" / project_id / "workflow_state.yml"
            ).resolve()
            if resolved_state_path is None:
                resolved_state_path = str(expected_nested)
            elif Path(resolved_state_path).expanduser().resolve().parent != expected_nested.parent:
                raise ValidationError(
                    "project_id does not match the project directory in state_path"
                )
        if resolved_state_path is None:
            resolved_state_path = str(safe_project_root / ".research" / "workflow_state.yml")
        safe_state_path = _mcp_workflow_state_path(
            resolved_state_path, project_root=str(safe_project_root)
        )
        if safe_state_path is not None:
            resolved_candidate = Path(safe_state_path)
            if (
                resolved_candidate.parent.parent.name == "projects"
                and resolved_candidate.parent.parent.parent.name == ".research"
            ):
                dir_project_id = resolved_candidate.parent.name
                expected_wf_id = f"workspace-{dir_project_id}"
                if resolved_workflow_id is None:
                    resolved_workflow_id = expected_wf_id
                elif resolved_workflow_id != expected_wf_id:
                    raise ValidationError(
                        f"workspace project workflow_id must be {expected_wf_id!r} for {dir_project_id!r}"
                    )
        return initialize_workflow(
            safe_project_root,
            workflow_id=resolved_workflow_id,
            state_path=safe_state_path,
            policy_path=_mcp_workflow_aux_path(policy_path),
            checkpoint_ref=_mcp_workflow_aux_path(checkpoint_ref),
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def workflow_status(state_path: str) -> dict[str, Any]:
    """Return validated workflow status and recovery state."""
    try:
        from research_hub.workflow_runtime import workflow_status as _status

        return _status(_mcp_workflow_state_path(state_path))
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def workflow_validate(state_path: str) -> dict[str, Any]:
    """Validate v1.0 or v1.1 state without mutating it."""
    try:
        from research_hub.workflow_runtime import validate_workflow

        return validate_workflow(_mcp_workflow_state_path(state_path))
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def workflow_decide(
    state_path: str,
    outcome: str,
    actor: str,
    rationale: str,
    action_hash: str,
) -> dict[str, Any]:
    """Record an exact human accept, decline, revise, or cancel decision."""
    try:
        from research_hub.workflow_runtime import decide_workflow

        return decide_workflow(
            _mcp_workflow_state_path(state_path),
            outcome=outcome,
            actor=actor,
            rationale=rationale,
            action_hash=action_hash,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def workflow_resume(state_path: str) -> dict[str, Any]:
    """Resume only when policy, retry, terminal, and external-action guards allow it."""
    try:
        from research_hub.workflow_runtime import resume_workflow

        return resume_workflow(_mcp_workflow_state_path(state_path))
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def workflow_migrate(state_path: str, apply: bool = False) -> dict[str, Any]:
    """Dry-run a v1.0-to-v1.1 migration, or atomically apply it with backup."""
    try:
        from research_hub.workflow_runtime import migrate_workflow

        return migrate_workflow(_mcp_workflow_state_path(state_path), apply=apply)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def cleanup_garbage(
    bundles: bool = False,
    debug_logs: bool = False,
    artifacts: bool = False,
    everything: bool = False,
    keep_bundles: int = 2,
    debug_older_than_days: int = 30,
    keep_artifacts: int = 10,
    apply: bool = False,
) -> dict[str, Any]:
    """Garbage-collect accumulated research-hub files (v0.46+).

    Pass ``everything=True`` for the common case (bundles + debug logs +
    artifacts). Default mode lists candidates without deleting; pass
    ``apply=True`` to actually remove.

    Use when: user says "clean up", "free disk space", or "GC the vault".

    Returns ``{ok, total_bytes, files_deleted, dirs_deleted, candidates}``.
    """
    try:
        from research_hub.cleanup import collect_garbage, format_bytes

        cfg = get_config()
        do_b = bundles or everything
        do_d = debug_logs or everything
        do_a = artifacts or everything
        report = collect_garbage(
            cfg,
            do_bundles=do_b,
            do_debug_logs=do_d,
            do_artifacts=do_a,
            keep_bundles=keep_bundles,
            debug_older_than_days=debug_older_than_days,
            keep_artifacts=keep_artifacts,
            apply=apply,
        )
        return {
            "ok": True,
            "total_bytes": report.total_bytes,
            "total_human": format_bytes(report.total_bytes),
            "files_deleted": report.files_deleted,
            "dirs_deleted": report.dirs_deleted,
            "applied": report.apply,
            "candidates": (
                [{"kind": "bundle", "path": str(c.path), "bytes": c.size_bytes} for c in report.bundles]
                + [{"kind": "debug_log", "path": str(c.path), "bytes": c.size_bytes} for c in report.debug_logs]
                + [{"kind": "artifact", "path": str(c.path), "bytes": c.size_bytes} for c in report.artifacts]
            ),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def tidy_vault(apply_cleanup: bool = False) -> dict[str, Any]:
    """One-shot vault maintenance: doctor autofix + dedup rebuild + bases refresh + cleanup preview.

    Each sub-step is non-fatal — failures logged but don't abort the others.

    Use when: user says "tidy", "maintenance", "vault health check".

    Returns ``{ok, steps, total_duration_sec, cleanup_preview_bytes}``.
    """
    try:
        from research_hub.tidy import run_tidy

        report = run_tidy(apply_cleanup=apply_cleanup, print_progress=False)
        return {
            "ok": all(s.ok for s in report.steps),
            "steps": [{"name": s.name, "ok": s.ok, "detail": s.detail} for s in report.steps],
            "total_duration_sec": report.total_duration_sec,
            "cleanup_preview_bytes": report.cleanup_preview_bytes,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def collect_to_cluster(
    source: str,
    cluster_slug: str,
    skip_verify: bool = False,
    no_zotero: bool = False,
    dry_run: bool = False,
) -> dict:
    """Unified ingest. Auto-routes by source shape: DOI/arXiv -> add_paper, folder -> import_folder, URL -> .url file + import."""
    try:
        from research_hub.workflows import collect_to_cluster as _impl
        cfg = require_config()
        return _impl(
            cfg, source, cluster_slug=cluster_slug,
            skip_verify=skip_verify, no_zotero=no_zotero, dry_run=dry_run,
        )
    except Exception as exc:  # pragma: no cover
        return _tool_error(exc)


_WORKSPACE_INSPECT_OPERATIONS = frozenset({
    "list",
    "show",
    "gates",
    "dependencies-list",
    "stale-impact",
    "blind-spots",
    "flow-summary",
    "citations-export",
    "submission-readiness",
    "decision-preview",
    "run-receipt-list",
    "discovery-check",
    "discovery-view",
    "preview_text",
    "native-summary-context",
    "native-summary-read",
    "native-summary-export",
    "working-summary-context",
    "source_text_lookup",
})

_UNTRUSTED_TEXT_INSPECT_OPS = frozenset({
    "show",
    "citations-export",
    "discovery-view",
    "preview_text",
    "native-summary-context",
    "native-summary-read",
    "native-summary-export",
    "working-summary-context",
    "source_text_lookup",
})


@mcp.tool()
def workspace_inspect(
    root: str,
    operation: Literal[
        "list",
        "show",
        "gates",
        "dependencies-list",
        "stale-impact",
        "blind-spots",
        "flow-summary",
        "citations-export",
        "submission-readiness",
        "decision-preview",
        "run-receipt-list",
        "discovery-check",
        "discovery-view",
        "preview_text",
        "native-summary-context",
        "native-summary-read",
        "native-summary-export",
        "working-summary-context",
        "source_text_lookup",
    ],
    data: dict[str, Any] | None = None,
) -> dict:
    """Read-only inspection of workspace projects, analytics, gates, and citations.

    Performs NO mutations or writes. Pass ``root=""`` when the server was started with
    ``--root`` or ``RESEARCH_HUB_WORKSPACE_ROOT``. When to use: reading project snapshots, checking
    stage gates (`gates`), computing `blind-spots` or 5-stage `flow-summary`, exporting
    bibliographies (`citations-export` with `data={'project_id': ..., 'format': 'bibtex'|'ris'|'apa'|'pandoc',
    'only_included': False}`), or inspecting submission readiness and stale impact.
    Responses containing external paper abstracts or summaries carry `untrusted_content_hint=True`.
    """
    if operation not in _WORKSPACE_INSPECT_OPERATIONS:
        return {
            "ok": False,
            "error": f"Operation {operation!r} is not allowed on read-only workspace_inspect",
            "code": "invalid_request",
        }
    result = _call_mcp_workspace(root, "project", operation, data)
    if isinstance(result, dict) and operation in _UNTRUSTED_TEXT_INSPECT_OPS and result.get("ok"):
        result["untrusted_content_hint"] = True
    return result


@mcp.tool()
def workspace_project(
    root: str,
    operation: Literal[
        "create",
        "demo",
        "list",
        "show",
        "paper-authority",
        "decision-preview",
        "gates",
        "dependencies-list",
        "dependencies-add",
        "dependencies-remove",
        "stale-impact",
        "blind-spots",
        "flow-summary",
        "citations-export",
        "direction-review-check",
        "research-plan-check",
        "submission-readiness",
        "submission-waiver",
        "run-receipt-save",
        "run-receipt-list",
        "preview_text",
        "native-summary-context",
        "native-summary-import",
        "native-summary-read",
        "native-summary-export",
        "working-summary-context",
        "working-summary-save",
        "source_text",
        "source_text_lookup",
        "register",
        "record",
        "record-batch",
        "curate-source",
        "curate-batch",
        "screen-batch",
        "search",
        "bootstrap",
        "discovery-check",
        "discovery-save",
        "discovery-replay",
        "discovery-view",
    ],
    data: dict[str, Any] | None = None,
) -> dict:
    """Create, curate, screen, query, or register records/artifacts inside a workspace project.

    Prefer `workspace_inspect` for pure read-only queries (`show`, `blind-spots`, `flow-summary`,
    `citations-export`, `gates`). Use `curate-source` / `curate-batch` (`data={'project_id': ...,
    'items': [{'source_id': ..., 'category': ..., 'tags': [...], 'archived': False}],
    'expected_revision': ...}`) and `screen-batch` (`data={'project_id': ..., 'items': [{'source_id': ...,
    'decision': 'include'|'exclude'|'unscreened', 'rationale': ...}], 'expected_revision': ...}`) for
    atomic multi-paper curation (up to 50 items per call). Use `bootstrap` (`data={'project_id': ...,
    'query': ..., 'limit': 8}`) to retrieve initial OpenAlex/CrossRef records, deduplicate, and assign
    starter categories in one call. Search is read-only remotely.
    """
    return _call_mcp_workspace(root, "project", operation, data)


@mcp.tool()
def workspace_manuscript(
    root: str,
    operation: Literal[
        "bind",
        "rebind",
        "audit",
        "envelope",
        "verify-numbers",
        "ledger",
        "triad",
        "scoped-pass",
        "check",
        "apply-pass",
        "figure-style",
        "state",
        "impact",
    ],
    data: dict[str, Any] | None = None,
) -> dict:
    """Bind/rebind/state/audit/check/verify-numbers for the configured public writing bundle.

    Existing Word/LaTeX/Markdown originals are not rewritten. Audits are deterministic checks,
    not scientific acceptance or release permission.
    """
    return _call_mcp_workspace(root, "manuscript", operation, data)


@mcp.tool()
def workspace_task(
    root: str,
    operation: Literal[
        "create",
        "reconcile_preparation",
        "list",
        "show",
        "preview",
        "handoff",
        "run",
        "import",
        "decide",
        "cancel",
        "recover",
    ],
    data: dict[str, Any] | None = None,
) -> dict:
    """Durable task lifecycle (create/list/show/preview/run/handoff/import/cancel/recover/decide).

    A handoff is not completion. Import requires the original `input_hash`. Results await
    a local human decision; MCP cannot self-approve (`decide` returns `human_required`).
    """
    return _call_mcp_workspace(root, "task", operation, data, background=True)


@mcp.tool()
def workspace_action(
    root: str,
    operation: Literal[
        "prepare",
        "show",
        "decide",
        "execute",
        "reconcile",
        "recover",
    ],
    data: dict[str, Any] | None = None,
) -> dict:
    """Prepare/show/decide/execute/reconcile/recover a local accepted-proposal delivery.

    An exact local human decision is required; MCP cannot self-approve. Creates one new
    ZIP without overwriting original documents; not publication authorization.
    """
    return _call_mcp_workspace(root, "action", operation, data)


@mcp.tool()
def workspace_hygiene(
    root: str,
    operation: Literal["inspect", "cleanup"] = "inspect",
    data: dict[str, Any] | None = None,
) -> dict:
    """Inspect or safely clean reclaimable workspace accumulation (locks, old packets/ZIPs, search history, SQLite VACUUM).

    Dry-run by default; pass ``operation='cleanup'`` and ``data={'dry_run': False, 'categories': [...]}``
    to delete only verified reclaimable items without touching active evidence, manuscripts, or user edits.
    """
    payload = dict(data or {})
    if operation == "inspect":
        return _call_mcp_workspace(root, "workspace", "hygiene-inspect", payload)
    if "dry_run" not in payload:
        payload["dry_run"] = True
    return _call_mcp_workspace(root, "workspace", "hygiene-cleanup", payload)


@mcp.tool()
def verify_manuscript_citations(
    project_root: str,
    manuscript: str | None = None,
    bib: str | None = None,
    manuscript_slug: str | None = None,
    zotero_mode: Literal["auto", "off", "require"] = "auto",
    obsidian_mode: Literal["auto", "off", "require"] = "auto",
    obsidian_vault: str | None = None,
    verify_online: bool = False,
    enrichment: dict[str, Any] | str | None = None,
    write_local: bool = False,
    view: Literal["full", "summary"] = "full",
    inputs_only: bool = False,
) -> dict[str, Any]:
    """Check citations. Start with view="summary" for counts and one next check without manuscript text.

    Relative manuscript, bib and enrichment file paths start at project_root.
    Set inputs_only=True to read only the named manuscript and explicit bibliography or enrichment.
    Otherwise the project and configured connectors may be consulted. Full results contain excerpts and paths.
    A local quote match alone cannot establish scientific support.
    """
    from research_hub.citation_verifier import citation_review_summary, verify_manuscript_citations as _verify_citations

    if view not in ("full", "summary"):
        return {"ok": False, "error": "Choose summary or full for view."}
    try:
        validated_ms = _validate_mcp_args(manuscript_slug=manuscript_slug or None)["manuscript_slug"]

        report = _verify_citations(
            project_root=project_root,
            manuscript=manuscript,
            bib=bib,
            manuscript_slug=validated_ms,  # type: ignore[arg-type]
            zotero_mode=zotero_mode,
            obsidian_mode=obsidian_mode,
            obsidian_vault=obsidian_vault,
            verify_online=verify_online,
            enrichment=enrichment,
            write_local=write_local,
            inputs_only=inputs_only,
        )
        return citation_review_summary(report) if view == "summary" else report
    except Exception as exc:  # pragma: no cover - defensive boundary
        if view == "summary":
            return citation_review_summary({"ok": False})
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def sync_manuscript_citations(
    project_root: str,
    manuscript: str | None = None,
    bib: str | None = None,
    manuscript_slug: str | None = None,
    zotero_mode: Literal["auto", "off", "require"] = "auto",
    obsidian_mode: Literal["auto", "off", "require"] = "auto",
    obsidian_vault: str | None = None,
    enrichment: dict[str, Any] | str | None = None,
    cluster: str | None = None,
    approve_candidates: list[str] | str | None = None,
    attach_pdfs: bool = False,
    offline_trust_identifiers: bool = False,
    apply: bool = False,
    dry_run: bool | None = None,
    clean: bool = False,
) -> dict[str, Any]:
    """Preview citation sync to Obsidian and Zotero. Check the selected IDs, writes and backup reminder.

    Only use apply=True after explicit approval. dry_run=True always previews. Select approved
    additions with approve_candidates (IDs or "all"). Packet flags do not select candidates.
    """
    try:
        validated = _validate_mcp_args(
            manuscript_slug=manuscript_slug or None,
            cluster=cluster or None,
        )
        from research_hub.citation_verifier import sync_manuscript_citations as _sync_citations

        return _sync_citations(
            project_root=project_root,
            manuscript=manuscript,
            bib=bib,
            manuscript_slug=validated["manuscript_slug"],  # type: ignore[arg-type]
            zotero_mode=zotero_mode,
            obsidian_mode=obsidian_mode,
            obsidian_vault=obsidian_vault,
            enrichment=enrichment,
            cluster=validated["cluster"],  # type: ignore[arg-type]
            approve_candidates=approve_candidates,
            attach_pdfs=attach_pdfs,
            offline_trust_identifiers=offline_trust_identifiers,
            apply=apply,
            dry_run=dry_run,
            clean=clean,
        )
    except Exception as exc:  # pragma: no cover - defensive boundary
        return {"ok": False, "error": str(exc)}


if __name__ == "__main__":
    main(sys.argv[1:])
