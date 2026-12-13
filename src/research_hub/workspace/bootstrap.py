"""One-shot topic bootstrap: retrieve unverified candidate open metadata/abstracts into a workspace project."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from contextvars import copy_context
import time
import uuid
from typing import Any

from research_hub.locks import file_lock

from .core import Workspace, WorkspaceError, encoded, now, safe_path


_MAX_QUERY_CHARS = 500
_MIN_LIMIT = 1
_MAX_LIMIT = 15
_BOOTSTRAP_PROVIDER_TIMEOUT_S = 8.0


def _normalize_doi(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
    return cleaned


def _normalize_title(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    return " ".join(raw.lower().split())


def _derive_category(venue: str, fallback: str) -> str:
    cleaned = (venue or "").strip()
    if cleaned:
        short = cleaned.split("(")[0].split(" - ")[0].strip()
        if short and len(short) <= 36:
            return short
        if short:
            return short[:33].rstrip() + "..."
    fallback_clean = " ".join(fallback.split())
    return fallback_clean[:36] if fallback_clean else "Topic Bootstrap"


def _search_backend(backend_name: str, query: str, limit: int) -> list[Any]:
    if backend_name == "openalex":
        from research_hub.search.openalex import OpenAlexBackend

        backend = OpenAlexBackend(delay_seconds=0.05, timeout=_BOOTSTRAP_PROVIDER_TIMEOUT_S)
    elif backend_name == "crossref":
        from research_hub.search.crossref import CrossrefBackend

        backend = CrossrefBackend(timeout=_BOOTSTRAP_PROVIDER_TIMEOUT_S)
    else:
        raise WorkspaceError(f"Unsupported bootstrap provider: {backend_name}", "invalid_request")

    orig_request = getattr(type(backend), "_request", None)
    if callable(orig_request):
        request_errors: list[str] = []

        def _observed_request(*args: Any, **kwargs: Any) -> Any:
            response = orig_request(backend, *args, **kwargs)
            if response is None:
                request_errors.append(f"{backend_name} request failed")
            elif getattr(response, "status_code", None) != 200:
                request_errors.append(f"{backend_name} returned HTTP {getattr(response, 'status_code', 'unknown')}")
            else:
                try:
                    response.json()
                except ValueError:
                    request_errors.append(f"{backend_name} returned invalid JSON")
            return response

        backend._request = _observed_request
        papers = list(backend.search(query, limit=limit) or [])
        if request_errors:
            raise RuntimeError("; ".join(request_errors))
        return papers

    return list(backend.search(query, limit=limit) or [])


def bootstrap_project_topic(
    workspace: Workspace,
    project_id: str,
    *,
    query: str,
    limit: int = 8,
    providers: tuple[str, ...] = ("openalex", "crossref"),
) -> dict[str, Any]:
    """Retrieve initial candidate literature for *query*, deduplicate, ingest as unverified records, and assign starter categories."""
    workspace.project(project_id)
    if not isinstance(query, str) or not query.strip() or len(query.strip()) > _MAX_QUERY_CHARS:
        raise WorkspaceError("Bootstrap topic query must be 1 to 500 characters", "invalid_request")
    if type(limit) is not int or not (_MIN_LIMIT <= limit <= _MAX_LIMIT):
        raise WorkspaceError(
            f"Bootstrap limit must be an integer between {_MIN_LIMIT} and {_MAX_LIMIT}",
            "invalid_request",
        )

    cleaned_query = " ".join(query.strip().split())
    warnings: list[str] = []
    papers: list[Any] = []
    provider_used = ""
    providers_succeeded: list[str] = []
    providers_failed: list[str] = []

    provider_list = tuple(dict.fromkeys(providers))
    if provider_list:
        deadline = time.monotonic() + _BOOTSTRAP_PROVIDER_TIMEOUT_S
        executor = ThreadPoolExecutor(max_workers=min(2, len(provider_list)))
        futures = {
            provider: executor.submit(copy_context().run, _search_backend, provider, cleaned_query, limit)
            for provider in provider_list
        }
        try:
            for provider in provider_list:
                future = futures[provider]
                remaining = max(0.0, deadline - time.monotonic())
                try:
                    raw_papers = future.result(timeout=remaining)
                except FuturesTimeoutError:
                    future.cancel()
                    providers_failed.append(provider)
                    warnings.append(f"{provider} search timed out after {_BOOTSTRAP_PROVIDER_TIMEOUT_S:.0f}s.")
                    continue
                except Exception as exc:
                    providers_failed.append(provider)
                    warnings.append(f"{provider} search failed: {type(exc).__name__}")
                    continue

                providers_succeeded.append(provider)
                candidate_papers = [p for p in raw_papers if p and getattr(p, "title", "")]
                if candidate_papers:
                    papers = candidate_papers[:limit]
                    provider_used = provider
                    break
                warnings.append(f"{provider} returned 0 matching records.")
        finally:
            for future in futures.values():
                future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)

    lock_target = safe_path(workspace.root, f".research/projects/{project_id}/bootstrap")
    lock_target.parent.mkdir(parents=True, exist_ok=True)
    added_sources: list[dict[str, Any]] = []
    skipped_duplicates = 0

    with file_lock(lock_target):
        existing_sources = [r for r in workspace.records(project_id) if r.get("kind") == "source"]
        seen_dois = {
            norm
            for r in existing_sources
            if (norm := _normalize_doi((r.get("data") or {}).get("doi")))
        }
        seen_titles = {
            norm
            for r in existing_sources
            if (norm := _normalize_title((r.get("data") or {}).get("title")))
        }

        curations: list[dict[str, Any]] = []
        for idx, paper in enumerate(papers):
            title = " ".join(str(getattr(paper, "title", "") or "").split())
            if not title:
                continue
            doi = _normalize_doi(getattr(paper, "doi", ""))
            norm_title = _normalize_title(title)
            if (doi and doi in seen_dois) or (norm_title in seen_titles):
                skipped_duplicates += 1
                continue

            raw_url = str(getattr(paper, "url", "") or getattr(paper, "pdf_url", "") or "").strip()
            locator = f"https://doi.org/{doi}" if doi else (raw_url or f"urn:bootstrap:{project_id}:{idx}")
            raw_year = getattr(paper, "year", None)
            year_str = str(raw_year) if isinstance(raw_year, int) and 1000 <= raw_year <= 9999 else ""
            venue = str(getattr(paper, "venue", "") or "").strip()
            raw_authors = getattr(paper, "authors", None) or []
            authors = [a.strip() for a in raw_authors[:25] if isinstance(a, str) and a.strip()]
            abstract = " ".join(str(getattr(paper, "abstract", "") or "").split())
            if not abstract:
                reading_scope = "metadata"
                summary = ""
            elif len(abstract) <= 8000:
                reading_scope = "abstract"
                summary = abstract
            else:
                reading_scope = "abstract-snippet"
                summary = abstract[:7997] + "..."
            source_payload: dict[str, Any] = {
                "title": title,
                "locator": locator,
                "tags": ["topic-bootstrap", provider_used or "search"],
                "reading_scope": reading_scope,
                "summary": summary,
            }
            if doi:
                source_payload["doi"] = doi
            if year_str:
                source_payload["year"] = year_str
            if venue:
                source_payload["venue"] = venue
            if authors:
                source_payload["authors"] = authors

            saved = workspace.add_record(project_id, kind="source", data=source_payload)
            added_sources.append(saved)
            curations.append(
                {
                    "source_id": saved["id"],
                    "category": _derive_category(venue, cleaned_query),
                }
            )
            if doi:
                seen_dois.add(doi)
            seen_titles.add(norm_title)

        if curations:
            workspace.add_records_batch(project_id, kind="source_curation", items=curations)

        no_results = (
            not added_sources
            and not skipped_duplicates
            and bool(providers_succeeded)
            and not providers_failed
        )
        audit_record = {
            "query": cleaned_query,
            "provider": provider_used or ",".join(providers),
            "limit": limit,
            "retrieved_at": now(),
            "status": "completed" if (added_sources or skipped_duplicates or no_results) else "degraded",
            "added_count": len(added_sources),
            "skipped_duplicates": skipped_duplicates,
            "warnings": warnings,
        }
        with workspace.db(write=True) as db:
            db.execute(
                "INSERT INTO records VALUES (?,?,?,?)",
                (uuid.uuid4().hex, project_id, "search", encoded(audit_record)),
            )
        revision = workspace.project_revision(project_id)

    ok = bool(added_sources or skipped_duplicates or no_results)
    response: dict[str, Any] = {
        "ok": ok,
        "project_id": project_id,
        "query": cleaned_query,
        "provider": provider_used or None,
        "added_count": len(added_sources),
        "skipped_duplicates": skipped_duplicates,
        "skipped_count": skipped_duplicates,
        "sources": added_sources,
        "revision": revision,
        "warnings": warnings,
        "untrusted_content_hint": True,
    }
    if providers_succeeded:
        response["providers_succeeded"] = providers_succeeded
    if providers_failed:
        response["providers_failed"] = providers_failed
    if no_results:
        response["notice"] = "no_results"
    if not ok:
        response["error"] = "No bootstrap papers retrieved; external search provider unavailable."
        response["code"] = "provider_unavailable"
    return response
