"""Dry-run-first workspace hygiene inspection and safe reclaimable cleanup."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from typing import Any

from .core import Workspace, WorkspaceError, safe_path

_EXPORT_MANIFEST_NAME = ".hub-export-manifest.json"
_TERMINAL_PACKET_STATUSES = frozenset({"completed", "declined", "cancelled"})
_HYGIENE_CATEGORIES = (
    "stale_locks",
    "superseded_deliveries",
    "completed_task_packets",
    "stale_search_history",
    "orphan_exports",
    "sqlite_optimize",
)


def _is_linked_or_reparse(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        st = path.lstat()
    except OSError:
        return False
    return bool(
        getattr(st, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _parse_iso_utc(raw: object) -> float | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _is_lock_actively_held(lock_path: Path) -> bool:
    """Best-effort non-blocking check so active locks are never unlinked."""
    from research_hub.locks import is_lock_actively_held

    try:
        return is_lock_actively_held(lock_path)
    except ValueError as exc:
        raise WorkspaceError("Linked lock paths are not allowed", "unsafe_path") from exc


def _unlink_stale_lock_safely(lock_path: Path, *, cutoff_ts: float) -> bool:
    """Atomically verify staleness + non-held state and unlink while holding exclusion."""
    from research_hub.locks import unlink_stale_lock_safely

    try:
        return unlink_stale_lock_safely(lock_path, cutoff_ts=cutoff_ts)
    except ValueError as exc:
        raise WorkspaceError("Linked lock paths are not allowed", "unsafe_path") from exc


def _validate_categories(categories: list[str] | tuple[str, ...] | set[str] | None) -> set[str]:
    if categories is None:
        return set(_HYGIENE_CATEGORIES)
    if not isinstance(categories, (list, tuple, set, frozenset)):
        raise WorkspaceError("categories must be a list of hygiene category names", "invalid_request")
    selected: set[str] = set()
    for item in categories:
        if not isinstance(item, str) or item.strip() not in _HYGIENE_CATEGORIES:
            raise WorkspaceError(
                f"Unsupported hygiene category {item!r}; choose from {', '.join(_HYGIENE_CATEGORIES)}",
                "invalid_request",
            )
        selected.add(item.strip())
    return selected


def _collect_stale_locks(
    workspace: Workspace,
    *,
    now_ts: float,
    stale_lock_hours: float,
) -> list[dict[str, Any]]:
    cutoff = now_ts - max(0.0, stale_lock_hours) * 3600.0
    candidates: list[Path] = []

    locks_dir = safe_path(workspace.root, ".research/.locks")
    if _is_linked_or_reparse(locks_dir):
        raise WorkspaceError("Linked paths are not allowed", "unsafe_path")
    if locks_dir.is_dir():
        for child in sorted(locks_dir.iterdir(), key=lambda p: p.name):
            if _is_linked_or_reparse(child):
                raise WorkspaceError("Linked paths are not allowed", "unsafe_path")
            if child.is_file() and child.suffix.lower() == ".lock":
                candidates.append(child)

    projects_dir = safe_path(workspace.root, ".research/projects")
    if _is_linked_or_reparse(projects_dir):
        raise WorkspaceError("Linked paths are not allowed", "unsafe_path")
    if projects_dir.is_dir():
        for pdir in sorted(projects_dir.iterdir(), key=lambda p: p.name):
            if _is_linked_or_reparse(pdir):
                raise WorkspaceError("Linked paths are not allowed", "unsafe_path")
            if pdir.is_dir():
                lock_file = safe_path(workspace.root, pdir / "bootstrap.lock")
                if _is_linked_or_reparse(lock_file):
                    raise WorkspaceError("Linked paths are not allowed", "unsafe_path")
                if lock_file.is_file():
                    candidates.append(lock_file)

    exports_dir = safe_path(workspace.root, ".research/exports")
    if _is_linked_or_reparse(exports_dir):
        raise WorkspaceError("Linked paths are not allowed", "unsafe_path")
    if exports_dir.is_dir():
        for child in sorted(exports_dir.iterdir(), key=lambda p: p.name):
            if _is_linked_or_reparse(child):
                raise WorkspaceError("Linked paths are not allowed", "unsafe_path")
            if child.is_file() and child.name.startswith(".") and child.suffix.lower() == ".lock":
                candidates.append(child)

    items: list[dict[str, Any]] = []
    for path in candidates:
        resolved = safe_path(workspace.root, path)
        try:
            st = resolved.stat()
        except OSError:
            continue
        if st.st_mtime >= cutoff:
            continue
        if _is_lock_actively_held(resolved):
            continue
        rel_path = resolved.relative_to(workspace.root).as_posix()
        items.append({
            "path": rel_path,
            "bytes": int(st.st_size),
            "age_hours": round((now_ts - st.st_mtime) / 3600.0, 2),
        })
    return items


def _collect_superseded_deliveries(
    workspace: Workspace,
    db: sqlite3.Connection,
) -> tuple[list[dict[str, Any]], int]:
    rows = db.execute(
        "SELECT id, project, body FROM actions ORDER BY rowid ASC"
    ).fetchall()
    completed_by_project: dict[str, list[tuple[int, str, str, dict[str, Any]]]] = {}
    for seq_idx, row in enumerate(rows):
        try:
            doc = json.loads(row[2])
        except (ValueError, TypeError):
            continue
        if not isinstance(doc, dict):
            continue
        if doc.get("kind") != "delivery_bundle" or doc.get("status") != "completed":
            continue
        pid = str(doc.get("project_id") or row[1] or "")
        updated_at = str(doc.get("updated_at") or "")
        completed_by_project.setdefault(pid, []).append((seq_idx, updated_at, str(row[0]), doc))

    items: list[dict[str, Any]] = []
    kept_latest = 0
    for pid, entries in sorted(completed_by_project.items()):
        entries.sort(key=lambda entry: (entry[1], entry[0]), reverse=True)
        kept_latest += 1
        for _, _, aid, doc in entries[1:]:
            rel = doc.get("output_path") or f".research/deliveries/{aid}.zip"
            if not isinstance(rel, str) or not rel.endswith(".zip"):
                continue
            try:
                target = safe_path(workspace.root, rel)
            except WorkspaceError as exc:
                if exc.code == "unsafe_path":
                    raise
                continue
            if _is_linked_or_reparse(target):
                raise WorkspaceError("Linked delivery paths are not allowed", "unsafe_path")
            if not target.is_file():
                continue
            try:
                sz = int(target.stat().st_size)
            except OSError:
                continue
            items.append({
                "path": target.relative_to(workspace.root).as_posix(),
                "bytes": sz,
                "project_id": pid,
                "action_id": aid,
            })
    return items, kept_latest


def _collect_completed_task_packets(
    workspace: Workspace,
    db: sqlite3.Connection,
    *,
    now_ts: float,
    completed_packet_days: float,
) -> tuple[list[dict[str, Any]], int]:
    cutoff = now_ts - max(0.0, completed_packet_days) * 86400.0
    rows = db.execute("SELECT id, project, body FROM tasks ORDER BY rowid ASC").fetchall()
    items: list[dict[str, Any]] = []
    active_or_pending = 0
    for row in rows:
        tid = str(row[0])
        pid = str(row[1])
        try:
            task = json.loads(row[2])
        except (ValueError, TypeError):
            continue
        if not isinstance(task, dict):
            continue
        status = str(task.get("status") or "")
        if status not in _TERMINAL_PACKET_STATUSES:
            active_or_pending += 1
            continue
        pkt_rel = f".research/tasks/{tid}/packet.json"
        pkt_path = safe_path(workspace.root, pkt_rel)
        if _is_linked_or_reparse(pkt_path.parent) or _is_linked_or_reparse(pkt_path):
            raise WorkspaceError("Linked task packet paths are not allowed", "unsafe_path")
        if not pkt_path.is_file():
            continue
        try:
            st = pkt_path.stat()
        except OSError:
            continue
        updated_ts = _parse_iso_utc(task.get("updated_at"))
        effective_ts = min(updated_ts, st.st_mtime) if updated_ts is not None else st.st_mtime
        if effective_ts >= cutoff:
            continue
        items.append({
            "path": pkt_path.relative_to(workspace.root).as_posix(),
            "bytes": int(st.st_size),
            "task_id": tid,
            "project_id": pid,
            "status": status,
            "age_days": round((now_ts - effective_ts) / 86400.0, 2),
        })
    return items, active_or_pending


def _collect_stale_search_history(
    db: sqlite3.Connection,
    *,
    keep_searches_per_project: int,
) -> tuple[list[dict[str, Any]], int]:
    keep_n = max(0, int(keep_searches_per_project))
    rows = db.execute(
        "SELECT id, project, length(CAST(body AS BLOB)) AS byte_len "
        "FROM records WHERE kind='search' ORDER BY project ASC, rowid DESC"
    ).fetchall()
    seen_per_project: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    kept_count = 0
    for row in rows:
        rid = str(row[0])
        pid = str(row[1])
        byte_len = int(row[2] or 0)
        count = seen_per_project.get(pid, 0) + 1
        seen_per_project[pid] = count
        if count <= keep_n:
            kept_count += 1
            continue
        items.append({
            "id": rid,
            "project_id": pid,
            "bytes": byte_len,
        })
    return items, kept_count


def _read_manifest_files(manifest_path: Path) -> dict[str, str]:
    if _is_linked_or_reparse(manifest_path):
        raise WorkspaceError("Linked export manifest is not allowed", "unsafe_path")
    if not manifest_path.is_file():
        return {}
    try:
        loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(loaded, dict):
        return {}
    raw_files = loaded.get("files") if isinstance(loaded.get("files"), dict) else {}
    out: dict[str, str] = {}
    for rel_name, digest_hex in raw_files.items():
        if isinstance(rel_name, str) and rel_name.strip() and isinstance(digest_hex, str) and digest_hex.strip():
            out[rel_name.strip().replace("\\", "/")] = digest_hex.strip().lower()
    return out


def _collect_orphan_exports(
    workspace: Workspace,
    active_project_ids: set[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    exports_dir = safe_path(workspace.root, ".research/exports")
    if _is_linked_or_reparse(exports_dir):
        raise WorkspaceError("Linked exports directory is not allowed", "unsafe_path")
    if not exports_dir.is_dir():
        return [], []

    items: list[dict[str, Any]] = []
    preserved_user_edits: list[str] = []

    def _scan_dir(
        export_root: Path,
        pid: str,
        *,
        managed_meta_names: set[str],
        use_manifest: bool,
    ) -> None:
        if _is_linked_or_reparse(export_root):
            raise WorkspaceError("Linked export directory is not allowed", "unsafe_path")
        recorded_files = _read_manifest_files(export_root / _EXPORT_MANIFEST_NAME) if use_manifest else {}
        stack: list[Path] = [export_root]
        while stack:
            cur = stack.pop()
            if _is_linked_or_reparse(cur):
                raise WorkspaceError("Linked export path is not allowed", "unsafe_path")
            for child in sorted(cur.iterdir(), key=lambda p: p.name):
                if _is_linked_or_reparse(child):
                    raise WorkspaceError("Linked export path is not allowed", "unsafe_path")
                if child.is_dir():
                    stack.append(child)
                    continue
                if not child.is_file():
                    continue
                resolved = safe_path(workspace.root, child)
                rel_to_ws = resolved.relative_to(workspace.root).as_posix()
                rel_to_export = resolved.relative_to(export_root).as_posix()
                try:
                    sz = int(resolved.stat().st_size)
                    actual_sha = hashlib.sha256(resolved.read_bytes()).hexdigest()
                except OSError:
                    preserved_user_edits.append(rel_to_ws)
                    continue
                if rel_to_export in managed_meta_names:
                    items.append({
                        "path": rel_to_ws,
                        "bytes": sz,
                        "sha256": actual_sha,
                        "project_id": pid,
                        "export_dir": export_root.relative_to(workspace.root).as_posix(),
                        "is_meta": True,
                    })
                    continue
                if use_manifest:
                    recorded_sha = recorded_files.get(rel_to_export)
                    if recorded_sha is not None and hmac.compare_digest(actual_sha, recorded_sha):
                        items.append({
                            "path": rel_to_ws,
                            "bytes": sz,
                            "sha256": actual_sha,
                            "project_id": pid,
                            "export_dir": export_root.relative_to(workspace.root).as_posix(),
                            "is_meta": False,
                        })
                        continue
                preserved_user_edits.append(rel_to_ws)

    for child in sorted(exports_dir.iterdir(), key=lambda p: p.name):
        if _is_linked_or_reparse(child):
            raise WorkspaceError("Linked export path is not allowed", "unsafe_path")
        if not child.is_dir():
            continue
        name = child.name
        if name.startswith("notebooklm-"):
            pid = name[len("notebooklm-"):]
            if pid and pid not in active_project_ids:
                _scan_dir(
                    child,
                    pid,
                    managed_meta_names={_EXPORT_MANIFEST_NAME, "manifest.json", "upload_receipt.json"},
                    use_manifest=True,
                )
        elif name.startswith("obsidian-"):
            pid = name[len("obsidian-"):]
            if pid and pid not in active_project_ids:
                _scan_dir(
                    child,
                    pid,
                    managed_meta_names={_EXPORT_MANIFEST_NAME, "manifest.json"},
                    use_manifest=True,
                )
        elif name == "zotero":
            for zchild in sorted(child.iterdir(), key=lambda p: p.name):
                if _is_linked_or_reparse(zchild):
                    raise WorkspaceError("Linked export path is not allowed", "unsafe_path")
                if zchild.is_dir() and zchild.name not in active_project_ids:
                    _scan_dir(
                        zchild,
                        zchild.name,
                        managed_meta_names={"sync_receipt.json"},
                        use_manifest=False,
                    )

    return items, sorted(set(preserved_user_edits))


def _sqlite_storage_stats(workspace: Workspace, db: sqlite3.Connection) -> dict[str, Any]:
    db_file = workspace.db_path
    wal_file = Path(str(db_file) + "-wal")
    shm_file = Path(str(db_file) + "-shm")
    sqlite_bytes = int(db_file.stat().st_size) if db_file.is_file() else 0
    wal_bytes = int(wal_file.stat().st_size) if wal_file.is_file() else 0
    shm_bytes = int(shm_file.stat().st_size) if shm_file.is_file() else 0
    page_size = int(db.execute("PRAGMA page_size").fetchone()[0] or 0)
    freelist_count = int(db.execute("PRAGMA freelist_count").fetchone()[0] or 0)
    freelist_bytes = page_size * freelist_count
    reclaimable_bytes = freelist_bytes + wal_bytes
    return {
        "eligible": reclaimable_bytes > 0,
        "sqlite_bytes": sqlite_bytes,
        "wal_bytes": wal_bytes,
        "shm_bytes": shm_bytes,
        "freelist_bytes": freelist_bytes,
        "reclaimable_bytes": reclaimable_bytes,
    }


def _empty_hygiene_report(*, dry_run: bool) -> dict[str, Any]:
    return {
        "ok": True,
        "dry_run": dry_run,
        "applied": not dry_run,
        "categories": {
            "stale_locks": {"count": 0, "bytes": 0, "items": []},
            "superseded_deliveries": {"count": 0, "bytes": 0, "items": []},
            "completed_task_packets": {"count": 0, "bytes": 0, "items": []},
            "stale_search_history": {"count": 0, "bytes": 0, "items": []},
            "orphan_exports": {"count": 0, "bytes": 0, "items": [], "preserved_user_edits": []},
            "sqlite_optimize": {
                "eligible": False,
                "sqlite_bytes": 0,
                "wal_bytes": 0,
                "shm_bytes": 0,
                "freelist_bytes": 0,
                "reclaimable_bytes": 0,
            },
        },
        "reclaimable_count": 0,
        "reclaimable_bytes": 0,
        "deleted_count": 0,
        "reclaimed_bytes": 0,
        "preserved_user_edits": [],
        "protected_summary": {
            "active_projects": 0,
            "kept_latest_deliveries": 0,
            "kept_recent_searches": 0,
            "active_or_pending_tasks": 0,
        },
    }


def inspect_workspace_hygiene(
    workspace: Workspace,
    *,
    stale_lock_hours: float = 24.0,
    completed_packet_days: float = 14.0,
    keep_searches_per_project: int = 25,
    categories: list[str] | tuple[str, ...] | set[str] | None = None,
) -> dict[str, Any]:
    """Read-only inspection of safe reclaimable workspace accumulation (never mutates DB or files)."""
    selected = _validate_categories(categories)
    if not workspace.db_path.exists():
        return _empty_hygiene_report(dry_run=True)

    now_ts = time.time()
    stale_locks = (
        _collect_stale_locks(workspace, now_ts=now_ts, stale_lock_hours=stale_lock_hours)
        if "stale_locks" in selected
        else []
    )
    with workspace.db() as db:
        active_projects = {str(r[0]) for r in db.execute("SELECT id FROM projects").fetchall()}
        if "superseded_deliveries" in selected:
            superseded_deliveries, kept_deliveries = _collect_superseded_deliveries(workspace, db)
        else:
            superseded_deliveries, kept_deliveries = [], 0
        if "completed_task_packets" in selected:
            completed_task_packets, active_tasks = _collect_completed_task_packets(
                workspace, db, now_ts=now_ts, completed_packet_days=completed_packet_days
            )
        else:
            completed_task_packets, active_tasks = [], 0
        if "stale_search_history" in selected:
            stale_search_history, kept_searches = _collect_stale_search_history(
                db, keep_searches_per_project=keep_searches_per_project
            )
        else:
            stale_search_history, kept_searches = [], 0
        sqlite_stats = (
            _sqlite_storage_stats(workspace, db)
            if "sqlite_optimize" in selected
            else {
                "eligible": False,
                "sqlite_bytes": 0,
                "wal_bytes": 0,
                "shm_bytes": 0,
                "freelist_bytes": 0,
                "reclaimable_bytes": 0,
            }
        )

    if "orphan_exports" in selected:
        orphan_exports, preserved_user_edits = _collect_orphan_exports(workspace, active_projects)
    else:
        orphan_exports, preserved_user_edits = [], []

    if "sqlite_optimize" in selected and stale_search_history:
        sqlite_stats["eligible"] = True

    cat_map: dict[str, dict[str, Any]] = {
        "stale_locks": {
            "count": len(stale_locks),
            "bytes": sum(i["bytes"] for i in stale_locks),
            "items": stale_locks,
        },
        "superseded_deliveries": {
            "count": len(superseded_deliveries),
            "bytes": sum(i["bytes"] for i in superseded_deliveries),
            "items": superseded_deliveries,
        },
        "completed_task_packets": {
            "count": len(completed_task_packets),
            "bytes": sum(i["bytes"] for i in completed_task_packets),
            "items": completed_task_packets,
        },
        "stale_search_history": {
            "count": len(stale_search_history),
            "bytes": sum(i["bytes"] for i in stale_search_history),
            "items": stale_search_history,
        },
        "orphan_exports": {
            "count": len(orphan_exports),
            "bytes": sum(i["bytes"] for i in orphan_exports),
            "items": orphan_exports,
            "preserved_user_edits": preserved_user_edits,
        },
        "sqlite_optimize": sqlite_stats,
    }
    reclaimable_count = (
        cat_map["stale_locks"]["count"]
        + cat_map["superseded_deliveries"]["count"]
        + cat_map["completed_task_packets"]["count"]
        + cat_map["stale_search_history"]["count"]
        + cat_map["orphan_exports"]["count"]
    )
    reclaimable_bytes = (
        cat_map["stale_locks"]["bytes"]
        + cat_map["superseded_deliveries"]["bytes"]
        + cat_map["completed_task_packets"]["bytes"]
        + cat_map["stale_search_history"]["bytes"]
        + cat_map["orphan_exports"]["bytes"]
        + int(sqlite_stats["reclaimable_bytes"])
    )
    return {
        "ok": True,
        "dry_run": True,
        "applied": False,
        "categories": cat_map,
        "reclaimable_count": reclaimable_count,
        "reclaimable_bytes": reclaimable_bytes,
        "deleted_count": 0,
        "reclaimed_bytes": 0,
        "preserved_user_edits": preserved_user_edits,
        "protected_summary": {
            "active_projects": len(active_projects),
            "kept_latest_deliveries": kept_deliveries,
            "kept_recent_searches": kept_searches,
            "active_or_pending_tasks": active_tasks,
        },
    }


def _prune_empty_dirs(root: Path, directory: Path) -> None:
    cur = directory
    while cur != root and cur.is_dir():
        if _is_linked_or_reparse(cur):
            break
        try:
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def apply_workspace_hygiene(
    workspace: Workspace,
    *,
    dry_run: bool = False,
    stale_lock_hours: float = 24.0,
    completed_packet_days: float = 14.0,
    keep_searches_per_project: int = 25,
    categories: list[str] | tuple[str, ...] | set[str] | None = None,
) -> dict[str, Any]:
    """Inspect and (unless dry_run=True) safely reclaim accumulated workspace residue."""
    selected = _validate_categories(categories)
    report = inspect_workspace_hygiene(
        workspace,
        stale_lock_hours=stale_lock_hours,
        completed_packet_days=completed_packet_days,
        keep_searches_per_project=keep_searches_per_project,
        categories=sorted(selected),
    )
    if dry_run or not workspace.db_path.exists():
        return report

    cat_map = report["categories"]
    deleted_count = 0
    reclaimed_bytes = 0

    # 1. Remove stale locks (re-verifying exclusivity + mtime while held so active/contended locks are safe)
    lock_cutoff = time.time() - max(0.0, stale_lock_hours) * 3600.0
    for item in cat_map["stale_locks"]["items"]:
        target = safe_path(workspace.root, item["path"])
        if _is_linked_or_reparse(target):
            raise WorkspaceError("Linked lock paths are not allowed", "unsafe_path")
        if target.is_file() and _unlink_stale_lock_safely(target, cutoff_ts=lock_cutoff):
            deleted_count += 1
            reclaimed_bytes += int(item["bytes"])

    # 2. Remove superseded completed delivery ZIPs (keeping latest completed per project)
    for item in cat_map["superseded_deliveries"]["items"]:
        target = safe_path(workspace.root, item["path"])
        if _is_linked_or_reparse(target):
            raise WorkspaceError("Linked delivery paths are not allowed", "unsafe_path")
        if target.is_file():
            try:
                target.unlink()
                deleted_count += 1
                reclaimed_bytes += int(item["bytes"])
            except OSError:
                pass

    # 3. Remove completed/declined/cancelled task packets >14d (and empty task dirs)
    tasks_root = safe_path(workspace.root, ".research/tasks")
    for item in cat_map["completed_task_packets"]["items"]:
        target = safe_path(workspace.root, item["path"])
        if _is_linked_or_reparse(target):
            raise WorkspaceError("Linked task packet paths are not allowed", "unsafe_path")
        if target.is_file():
            try:
                target.unlink()
                deleted_count += 1
                reclaimed_bytes += int(item["bytes"])
                _prune_empty_dirs(tasks_root, target.parent)
            except OSError:
                pass

    # 4. Remove orphan managed export files for deleted projects (re-verifying SHA-256 right before unlink)
    exports_root = safe_path(workspace.root, ".research/exports")
    orphan_items_ordered = sorted(
        cat_map["orphan_exports"]["items"],
        key=lambda x: (1 if x.get("is_meta") else 0, x["path"]),
    )
    edited_export_dirs: set[str] = set()
    for item in orphan_items_ordered:
        export_dir_key = str(item.get("export_dir") or "")
        if item.get("is_meta") and export_dir_key in edited_export_dirs:
            continue
        target = safe_path(workspace.root, item["path"])
        if _is_linked_or_reparse(target):
            raise WorkspaceError("Linked export paths are not allowed", "unsafe_path")
        if target.is_file():
            expected_sha = item.get("sha256")
            if isinstance(expected_sha, str) and expected_sha:
                try:
                    current_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                except OSError:
                    if not item.get("is_meta") and export_dir_key:
                        edited_export_dirs.add(export_dir_key)
                    continue
                if not hmac.compare_digest(current_sha, expected_sha):
                    if item["path"] not in report["preserved_user_edits"]:
                        report["preserved_user_edits"].append(item["path"])
                        report["preserved_user_edits"].sort()
                    if not item.get("is_meta") and export_dir_key:
                        edited_export_dirs.add(export_dir_key)
                    continue
            try:
                target.unlink()
                deleted_count += 1
                reclaimed_bytes += int(item["bytes"])
                _prune_empty_dirs(exports_root, target.parent)
            except OSError:
                pass

    # 5. Delete stale search history rows from SQLite (keeping latest 25 per project)
    search_items = cat_map["stale_search_history"]["items"]
    if search_items:
        with workspace.db(write=True) as db:
            for item in search_items:
                cur = db.execute(
                    "DELETE FROM records WHERE id=? AND project=? AND kind='search'",
                    (item["id"], item["project_id"]),
                )
                if cur.rowcount:
                    deleted_count += 1
                    reclaimed_bytes += int(item["bytes"])

    # 6. SQLite WAL truncate + PRAGMA optimize + VACUUM (outside transaction)
    sqlite_before = int(cat_map["sqlite_optimize"]["sqlite_bytes"]) + int(cat_map["sqlite_optimize"]["wal_bytes"])
    sqlite_after = sqlite_before
    sqlite_reclaimed = 0
    if "sqlite_optimize" in selected:
        safe_path(workspace.root, workspace.db_path)
        conn = sqlite3.connect(workspace.db_path, timeout=5, isolation_level=None)
        try:
            has_fts = bool(
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='records_fts'"
                ).fetchone()
            )
            if has_fts:
                try:
                    conn.execute("INSERT INTO records_fts(records_fts) VALUES ('optimize')")
                except sqlite3.OperationalError:
                    pass
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("PRAGMA optimize")
            conn.execute("VACUUM")
        finally:
            conn.close()
        wal_file = Path(str(workspace.db_path) + "-wal")
        sqlite_after = (
            (int(workspace.db_path.stat().st_size) if workspace.db_path.is_file() else 0)
            + (int(wal_file.stat().st_size) if wal_file.is_file() else 0)
        )
        sqlite_reclaimed = max(0, sqlite_before - sqlite_after)
        reclaimed_bytes += sqlite_reclaimed

    report["dry_run"] = False
    report["applied"] = True
    report["deleted_count"] = deleted_count
    report["reclaimed_bytes"] = reclaimed_bytes
    report["categories"]["sqlite_optimize"].update({
        "optimized": "sqlite_optimize" in selected,
        "sqlite_bytes_before": sqlite_before,
        "sqlite_bytes_after": sqlite_after,
        "sqlite_bytes_reclaimed": sqlite_reclaimed,
    })
    return report
