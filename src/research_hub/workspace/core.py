"""Project and artifact authority without relocating researchers' files.

SQLite owns project metadata and the execution ledger. Existing workflow YAML
and the writing skill's manuscript state remain separate authorities, referenced
here rather than copied into competing state machines.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import uuid


SUPPORTED_ARCHETYPES = (
    "empirical",
    "review",
    "formal",
    "qualitative",
    "simulation",
    "design-science",
    "mixed",
)
SUPPORTED_CONTRIBUTION_TYPES = (
    "empirical_delta",
    "methodological",
    "reframing",
    "synthesis",
)
SUPPORTED_PAPER_DIR_SCOPES = ("project", "root", "none")
SUPPORTED_ARTIFACT_EXTENSIONS = frozenset({
    ".md", ".tex", ".docx", ".pdf", ".csv", ".tsv", ".json", ".txt",
    ".png", ".svg", ".jpg", ".jpeg", ".xlsx", ".bib", ".py", ".r",
    ".parquet", ".npz", ".npy", ".h5", ".hdf5", ".nc", ".tif", ".tiff",
    ".rds", ".dta", ".sav", ".ipynb", ".jl", ".lean", ".v", ".thy",
    ".smt2", ".tla", ".agda", ".srt", ".vtt", ".eaf", ".qdpx",
    ".yaml", ".yml", ".toml", ".sql", ".rs", ".go", ".c", ".cpp", ".ts",
})


class WorkspaceError(ValueError):
    def __init__(self, message: str, code: str = "invalid_request"):
        super().__init__(message)
        self.code = code


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def encoded(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(encoded(value).encode("utf-8")).hexdigest()


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else _stream_hash(stream)


def _stream_hash(stream) -> str:
    value = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        value.update(block)
    return value.hexdigest()


def _expand_windows_short_path(path: Path) -> Path:
    """Normalize Windows 8.3 short-path components without resolving symlinks/junctions."""
    if os.name != "nt":
        return path
    import ctypes

    candidate = str(path.absolute())
    buf = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetLongPathNameW(candidate, buf, len(buf))
    if 0 < length < len(buf):
        return Path(buf.value)
    return path


def safe_path(root: Path, value: str | Path, *, exists: bool = False) -> Path:
    """Reject escape paths, symlinks and Windows junctions before file access."""
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = root / candidate
    else:
        try:
            candidate.absolute().relative_to(root)
        except ValueError:
            candidate = _expand_windows_short_path(candidate)
    try:
        relative = candidate.absolute().relative_to(root)
    except ValueError as exc:
        raise WorkspaceError("Path is outside the selected workspace", "unsafe_path") from exc
    if ".." in relative.parts:
        raise WorkspaceError("Parent traversal is not allowed", "unsafe_path")
    if any(":" in part or part.endswith((".", " ")) for part in relative.parts):
        raise WorkspaceError("Ambiguous path component is not allowed", "unsafe_path")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise WorkspaceError("Linked paths are not allowed", "unsafe_path")
        if current.exists() and getattr(current.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise WorkspaceError("Reparse paths are not allowed", "unsafe_path")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise WorkspaceError("Resolved path escapes the workspace", "unsafe_path")
    if exists and not resolved.is_file():
        raise WorkspaceError("The selected file does not exist", "missing_file")
    return resolved


def atomic_json(path: Path, value, *, replace: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".hub-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(encoded(value) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            for attempt in range(5):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    import time
                    time.sleep(0.02 * (attempt + 1))
        else:
            os.link(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


ROLES = {"main_manuscript", "evidence", "figure", "table", "supplement", "analysis", "reviewer_response"}
RECORD_FIELDS = {
    "question": ("text",), "source": ("title", "locator"), "claim": ("text",),
    "screening": ("source_id", "decision", "rationale"),
    "source_curation": ("source_id",),
    "analysis": ("question", "method", "result", "limitation"),
    "outline": ("section", "function", "claim", "evidence", "bridge"),
    "review": ("comment", "severity"),
}
SOURCE_CURATION_FIELDS = frozenset({"source_id", "category", "year", "authors", "venue", "relevance", "summary", "tags", "doi", "archived"})
DEPENDENCY_NODE_KINDS = frozenset({"artifact", "source", "analysis", "claim", "figure", "table", "manuscript", "run"})
DEPENDENCY_RELATIONS = frozenset({"derived_from", "cites", "supports", "renders", "feeds", "validates"})

_SCOPE_RANK: dict[str, int] = {
    "unknown": 0,
    "not-read": 0,
    "unread": 0,
    "note-metadata": 1,
    "metadata-only": 1,
    "metadata_only": 1,
    "metadata": 1,
    "title-only": 1,
    "abstract-snippet": 2,
    "snippet": 2,
    "abstract-only": 3,
    "abstract_only": 3,
    "abstract": 3,
    "selected-sections": 4,
    "partial-body": 4,
    "excerpt": 4,
    "full-text": 5,
    "fulltext": 5,
}


_RANK_CANONICAL: dict[int, str] = {
    0: "unknown",
    1: "metadata-only",
    2: "abstract-snippet",
    3: "abstract-only",
    4: "selected-sections",
    5: "full-text",
}


_SCOPE_ALIASES: dict[str, str] = {
    "fulltext": "full-text",
    "abstract_only": "abstract-only",
    "metadata_only": "metadata-only",
}


def _canonical_scope_alias(value: str) -> str:
    return _SCOPE_ALIASES.get(value.casefold(), value)


def _clean_scope_value(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"[\r\n\x85\u2028\u2029]+", " ", value).strip()


def resolve_reading_scope(data: Mapping[str, object]) -> str:
    """Resolve canonical reading_scope, failing closed to the narrower level on disagreement."""
    if not isinstance(data, Mapping):
        return "unknown"
    scope = _clean_scope_value(data.get("reading_scope"))
    level = _clean_scope_value(data.get("reading_level"))
    if not scope and not level:
        return "unknown"
    if scope and not level:
        return _canonical_scope_alias(scope)
    if level and not scope:
        return _canonical_scope_alias(level)
    if scope == level:
        return _canonical_scope_alias(scope)
    scope_key = scope.casefold()
    level_key = level.casefold()
    scope_rank = _SCOPE_RANK.get(scope_key, 1)
    level_rank = _SCOPE_RANK.get(level_key, 1)
    if level_rank < scope_rank:
        return _canonical_scope_alias(level)
    if scope_rank < level_rank:
        return _canonical_scope_alias(scope)
    if scope_key in _SCOPE_RANK and level_key in _SCOPE_RANK:
        return _RANK_CANONICAL[scope_rank]
    return min(scope, level, key=lambda item: item.casefold())


def _clean_text_field(value: object, *, name: str, limit: int) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise WorkspaceError(f"{name} must be valid UTF-8 text")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise WorkspaceError(f"{name} must be valid UTF-8 text") from exc
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise WorkspaceError(f"{name} must be at most {limit} characters")
    return cleaned


def _clean_list_field(value: object, *, name: str, max_items: int, item_limit: int) -> list[str]:
    if isinstance(value, str):
        delimiter = r"[;；\n]+" if re.search(r"[;；\n]", value) else r"[,，]+"
        raw_items = [part for part in re.split(delimiter, value)]
    elif isinstance(value, list):
        raw_items = value
    else:
        raise WorkspaceError(f"{name} must be a list of strings")
    items: list[str] = []
    for entry in raw_items:
        cleaned = _clean_text_field(entry, name=name, limit=item_limit)
        if cleaned:
            items.append(cleaned)
    if len(items) > max_items:
        raise WorkspaceError(f"{name} supports at most {max_items} entries")
    return items


def _clean_tags_field(value: object, *, max_items: int = 30, item_limit: int = 80) -> list[str]:
    if isinstance(value, str):
        raw_items = [part for part in re.split(r"[;；,，\n]+", value)]
    elif isinstance(value, list):
        raw_items = value
    else:
        raise WorkspaceError("tags must be a list of strings")
    seen: set[str] = set()
    items: list[str] = []
    for entry in raw_items:
        cleaned = _clean_text_field(entry, name="tags", limit=item_limit).lstrip("#").strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            items.append(cleaned)
    if len(items) > max_items:
        raise WorkspaceError(f"tags supports at most {max_items} entries")
    return items


def _clean_year_field(value: object) -> str:
    if isinstance(value, bool):
        raise WorkspaceError("year must be a 4-digit year or empty")
    if isinstance(value, int):
        if 1000 <= value <= 2100:
            return str(value)
        raise WorkspaceError("year must be a 4-digit year between 1000 and 2100")
    cleaned = _clean_text_field(value, name="year", limit=16)
    if not cleaned:
        return ""
    if not re.fullmatch(r"\d{4}", cleaned) or not (1000 <= int(cleaned) <= 2100):
        raise WorkspaceError("year must be a 4-digit year between 1000 and 2100")
    return cleaned


def _validate_source_curation(data: dict) -> dict:
    extra = set(data) - SOURCE_CURATION_FIELDS
    if extra:
        raise WorkspaceError(f"Unsupported source_curation fields: {', '.join(sorted(extra))}")
    normalized: dict = {"source_id": _clean_text_field(data.get("source_id"), name="source_id", limit=128)}
    if "category" in data:
        normalized["category"] = _clean_text_field(data["category"], name="category", limit=120)
    if "year" in data:
        normalized["year"] = _clean_year_field(data["year"])
    if "authors" in data:
        normalized["authors"] = _clean_list_field(data["authors"], name="authors", max_items=50, item_limit=200)
    if "venue" in data:
        normalized["venue"] = _clean_text_field(data["venue"], name="venue", limit=300)
    if "relevance" in data:
        normalized["relevance"] = _clean_text_field(data["relevance"], name="relevance", limit=4000)
    if "summary" in data:
        normalized["summary"] = _clean_text_field(data["summary"], name="summary", limit=20000)
    if "tags" in data:
        normalized["tags"] = _clean_tags_field(data["tags"], max_items=30, item_limit=80)
    if "doi" in data:
        normalized["doi"] = _clean_text_field(data["doi"], name="doi", limit=200)
    if "archived" in data:
        if not isinstance(data["archived"], bool):
            raise WorkspaceError("archived must be a boolean")
        normalized["archived"] = data["archived"]
    return normalized


def _inspect_paper_dir(root_path: Path, rel_dir: str) -> dict | None:
    candidate = safe_path(root_path, rel_dir)
    if not candidate.is_dir():
        return None
    files: dict[str, str] = {}
    for fname in ("claims.yml", "figures.yml"):
        fpath = safe_path(root_path, f"{rel_dir}/{fname}")
        if fpath.is_file():
            files[fname] = file_hash(fpath)
    if not files:
        return None
    return {"relative_path": rel_dir, "path": str(candidate), "files": files}


def _read_project_json_dict(root_path: Path, project_id: str) -> dict | None:
    try:
        pj_path = safe_path(root_path, f".research/projects/{project_id}/project.json")
    except WorkspaceError:
        return None
    if not pj_path.is_file():
        return None
    try:
        data = json.loads(pj_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _project_json_paper_scope(root_path: Path, project_id: str) -> str | None:
    data = _read_project_json_dict(root_path, project_id)
    if not isinstance(data, dict):
        return None
    raw_scope = data.get("paper_dir_scope")
    if isinstance(raw_scope, str):
        norm = raw_scope.strip().lower()
        if norm in SUPPORTED_PAPER_DIR_SCOPES:
            return norm
    return None


def _sync_project_json_paper_scope(root_path: Path, project_id: str, paper_dir_scope: str | None) -> None:
    try:
        pj_path = safe_path(root_path, f".research/projects/{project_id}/project.json")
    except WorkspaceError:
        return
    if not pj_path.is_file():
        return
    try:
        data = json.loads(pj_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return
    if not isinstance(data, dict):
        return
    if paper_dir_scope is None:
        data.pop("paper_dir_scope", None)
    else:
        data["paper_dir_scope"] = paper_dir_scope
    atomic_json(pj_path, data)


def _count_filesystem_projects(root_path: Path) -> int:
    try:
        projects_parent = safe_path(root_path, ".research/projects")
    except WorkspaceError:
        return 2
    if not projects_parent.is_dir():
        return 0
    try:
        return sum(1 for entry in projects_parent.iterdir() if entry.is_dir())
    except OSError:
        return 2


def resolve_project_paper_authority(
    root: Path,
    project_id: str | None = None,
    *,
    project_meta: dict | None = None,
    multi_project: bool = False,
) -> dict:
    """Resolve the single authoritative .paper/ directory for a project."""
    root_path = Path(root).resolve()
    configured_scope = project_meta.get("paper_dir_scope") if isinstance(project_meta, dict) else None
    if configured_scope is not None:
        if not isinstance(configured_scope, str) or configured_scope.strip().lower() not in SUPPORTED_PAPER_DIR_SCOPES:
            raise WorkspaceError("Unsupported paper_dir_scope; use 'project', 'root', or 'none'", "invalid_request")
        configured_scope = configured_scope.strip().lower()
    elif project_id:
        configured_scope = _project_json_paper_scope(root_path, project_id)
    if configured_scope is not None:
        if configured_scope == "none":
            return {
                "status": "absent",
                "scope": "sql_only",
                "configured_scope": "none",
                "path": None,
                "relative_path": None,
                "files": {},
                "warning": None,
            }
        if configured_scope == "project":
            if not project_id:
                raise WorkspaceError("project_id is required when paper_dir_scope is 'project'", "invalid_request")
            rel = f".research/projects/{project_id}/.paper"
            info = _inspect_paper_dir(root_path, rel)
            if info:
                return {"status": "active", "scope": "project", "configured_scope": "project", **info, "warning": None}
            return {
                "status": "absent",
                "scope": "sql_only",
                "configured_scope": "project",
                "path": None,
                "relative_path": None,
                "files": {},
                "warning": f"Configured project .paper/ at {rel} has no claims.yml or figures.yml.",
            }
        info = _inspect_paper_dir(root_path, ".paper")
        if info:
            return {"status": "active", "scope": "root", "configured_scope": "root", **info, "warning": None}
        return {
            "status": "absent",
            "scope": "sql_only",
            "configured_scope": "root",
            "path": None,
            "relative_path": None,
            "files": {},
            "warning": "Configured root .paper/ has no claims.yml or figures.yml.",
        }

    project_info = _inspect_paper_dir(root_path, f".research/projects/{project_id}/.paper") if project_id else None
    root_info = _inspect_paper_dir(root_path, ".paper")
    if project_info and root_info:
        return {
            "status": "ambiguous",
            "scope": "ambiguous",
            "configured_scope": None,
            "path": None,
            "relative_path": None,
            "candidates": [project_info["relative_path"], root_info["relative_path"]],
            "files": {},
            "warning": (
                f"Ambiguous .paper/ authority: both {project_info['relative_path']} and "
                f"{root_info['relative_path']} contain claims.yml/figures.yml; "
                "configure paper_dir_scope ('project', 'root', or 'none')."
            ),
        }
    if project_info:
        return {"status": "active", "scope": "project", "configured_scope": None, **project_info, "warning": None}
    effective_multi_project = bool(multi_project) or (_count_filesystem_projects(root_path) > 1)
    if root_info:
        if not effective_multi_project:
            return {"status": "active", "scope": "root", "configured_scope": None, **root_info, "warning": None}
        return {
            "status": "absent",
            "scope": "sql_only",
            "configured_scope": None,
            "path": None,
            "relative_path": None,
            "files": {},
            "warning": "Root .paper/ is ignored in multi-project workspaces unless paper_dir_scope is explicitly set to 'root'.",
        }
    return {
        "status": "absent",
        "scope": "sql_only",
        "configured_scope": None,
        "path": None,
        "relative_path": None,
        "files": {},
        "warning": None,
    }


class Workspace:
    def __init__(self, root: str | Path):
        from research_hub.run_provenance import _has_any_linked_ancestor

        raw_input = Path(root).expanduser()
        original = raw_input.absolute()
        if _has_any_linked_ancestor(raw_input) or _has_any_linked_ancestor(original):
            raise WorkspaceError("Workspace root must not be a linked directory", "unsafe_path")
        self.raw_root = original
        self.root = original.resolve()
        self.control = safe_path(self.root, ".research")
        self.db_path = safe_path(self.root, ".research/workspace.sqlite3")

    @contextmanager
    def db(self, *, write: bool = False):
        if not write and not self.db_path.exists():
            raise WorkspaceError("No workspace yet; create a project first", "not_initialized")
        safe_path(self.root, self.db_path)
        if write:
            self.control.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path if write else self.db_path.as_uri() + "?mode=ro", timeout=5, uri=not write)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            if write:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS artifacts (id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), body TEXT NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), kind TEXT NOT NULL, body TEXT NOT NULL)")
                connection.execute("CREATE INDEX IF NOT EXISTS idx_records_project_kind ON records(project, kind)")
                connection.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), body TEXT NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES tasks(id), body TEXT NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), body TEXT NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS workspace_metadata (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
                connection.execute("INSERT OR IGNORE INTO workspace_metadata VALUES ('instance_id', ?)", (str(uuid.uuid4()),))
                connection.execute("CREATE TABLE IF NOT EXISTS prepare_requests (project TEXT NOT NULL REFERENCES projects(id), request_key TEXT NOT NULL, task_id TEXT NOT NULL UNIQUE REFERENCES tasks(id), payload_digest TEXT NOT NULL, PRIMARY KEY(project, request_key))")
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS artifact_dependencies ("
                    "id TEXT PRIMARY KEY, "
                    "project TEXT NOT NULL REFERENCES projects(id), "
                    "upstream_kind TEXT NOT NULL, "
                    "upstream_id TEXT NOT NULL, "
                    "upstream_sha256 TEXT, "
                    "downstream_kind TEXT NOT NULL, "
                    "downstream_id TEXT NOT NULL, "
                    "relation TEXT NOT NULL, "
                    "note TEXT NOT NULL DEFAULT '', "
                    "created_at TEXT NOT NULL, "
                    "UNIQUE(project, upstream_kind, upstream_id, downstream_kind, downstream_id, relation))"
                )
                self._ensure_records_fts(connection)
            from ._source_storage import check_schema
            check_schema(connection)
            yield connection
            if write:
                connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _ensure_records_fts(connection: sqlite3.Connection) -> None:
        """Create and sync the FTS5 index for records when SQLite supports FTS5."""
        try:
            had_fts = bool(
                connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='records_fts'"
                ).fetchone()
            )
            connection.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS records_fts "
                "USING fts5(body, content='records', content_rowid='rowid')"
            )
            connection.execute(
                "CREATE TRIGGER IF NOT EXISTS records_fts_ai AFTER INSERT ON records BEGIN "
                "INSERT INTO records_fts(rowid, body) VALUES (new.rowid, new.body); "
                "END"
            )
            connection.execute(
                "CREATE TRIGGER IF NOT EXISTS records_fts_ad AFTER DELETE ON records BEGIN "
                "INSERT INTO records_fts(records_fts, rowid, body) VALUES ('delete', old.rowid, old.body); "
                "END"
            )
            connection.execute(
                "CREATE TRIGGER IF NOT EXISTS records_fts_au AFTER UPDATE ON records BEGIN "
                "INSERT INTO records_fts(records_fts, rowid, body) VALUES ('delete', old.rowid, old.body); "
                "INSERT INTO records_fts(rowid, body) VALUES (new.rowid, new.body); "
                "END"
            )
            if not had_fts:
                connection.execute("INSERT INTO records_fts(records_fts) VALUES ('rebuild')")
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if "fts5" in msg or "no such module" in msg:
                # Gracefully degrade when SQLite is compiled without FTS5.
                return
            raise

    @staticmethod
    def _fts5_match_query(query: str) -> str:
        tokens = re.findall(r"\w+", query, flags=re.UNICODE)
        if not tokens:
            return ""
        return " ".join('"' + tok.replace('"', '""') + '"*' for tok in tokens)

    def initialize_preparations(self) -> None:
        """Explicit startup upgrade; reads never initialize an empty workspace."""
        if self.db_path.exists():
            with self.db(write=True):
                pass

    def preparation_namespace(self) -> str | None:
        if not self.db_path.exists():
            return None
        with self.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_metadata'").fetchone():
                return None
            row = db.execute("SELECT value FROM workspace_metadata WHERE name='instance_id'").fetchone()
        return row[0] if row else None

    def list_projects(self) -> list[dict]:
        if not self.db_path.exists():
            return []
        with self.db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT body FROM projects ORDER BY id")]

    def create_project(
        self,
        *,
        id: str,
        title: str,
        archetype: str = "empirical",
        goal: str = "",
        contribution_type: str | None = None,
        paper_dir_scope: str | None = None,
    ) -> dict:
        if not isinstance(id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", id):
            raise WorkspaceError("Project ID must be 1–63 lowercase letters, digits or hyphens")
        if not isinstance(title, str) or not title.strip() or archetype not in SUPPORTED_ARCHETYPES:
            raise WorkspaceError(
                f"A title and supported archetype ({', '.join(SUPPORTED_ARCHETYPES)}) are required"
            )
        if not isinstance(goal, str):
            raise WorkspaceError("Goal must be text")
        if contribution_type is not None and contribution_type not in SUPPORTED_CONTRIBUTION_TYPES:
            raise WorkspaceError(
                f"Unsupported contribution_type ({', '.join(SUPPORTED_CONTRIBUTION_TYPES)})"
            )
        if paper_dir_scope is not None and paper_dir_scope not in SUPPORTED_PAPER_DIR_SCOPES:
            raise WorkspaceError("Unsupported paper_dir_scope; use 'project', 'root', or 'none'")
        project = {"id": id, "title": title.strip(), "archetype": archetype, "goal": goal, "created_at": now()}
        if contribution_type is not None:
            project["contribution_type"] = contribution_type
        effective_scope = paper_dir_scope
        if effective_scope is None:
            effective_scope = _project_json_paper_scope(self.root, id)
        if effective_scope is not None:
            project["paper_dir_scope"] = effective_scope
        with self.db(write=True) as db:
            if db.execute("SELECT 1 FROM projects WHERE id=?", (id,)).fetchone():
                raise WorkspaceError("Project already exists; existing data was preserved", "conflict")
            from research_hub.workflow_runtime import initialize_workflow, load_state
            workflow_path = safe_path(self.root, f".research/projects/{id}/workflow_state.yml")
            if workflow_path.exists():
                if load_state(workflow_path).get("workflow_id") != f"workspace-{id}":
                    raise WorkspaceError("Existing workflow belongs to another project", "conflict")
            else:
                initialize_workflow(self.root, workflow_id=f"workspace-{id}", state_path=workflow_path)
            db.execute("INSERT INTO projects VALUES (?,?)", (id, encoded(project)))
        if paper_dir_scope is not None:
            _sync_project_json_paper_scope(self.root, id, paper_dir_scope)
        return project

    def configure_project(self, project_id: str, *, paper_dir_scope: str | None = None) -> dict:
        if paper_dir_scope is not None and paper_dir_scope not in SUPPORTED_PAPER_DIR_SCOPES:
            raise WorkspaceError("Unsupported paper_dir_scope; use 'project', 'root', or 'none'", "invalid_request")
        with self.db(write=True) as db:
            row = db.execute("SELECT body FROM projects WHERE id=?", (project_id,)).fetchone()
            if row is None:
                raise WorkspaceError("Unknown project", "not_found")
            project = json.loads(row[0])
            if paper_dir_scope is None:
                project.pop("paper_dir_scope", None)
            else:
                project["paper_dir_scope"] = paper_dir_scope
            project["updated_at"] = now()
            db.execute("UPDATE projects SET body=? WHERE id=?", (encoded(project), project_id))
        _sync_project_json_paper_scope(self.root, project_id, paper_dir_scope)
        return project

    def project(self, project_id: str) -> dict:
        with self.db() as db:
            row = db.execute("SELECT body FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise WorkspaceError("Unknown project", "not_found")
        return json.loads(row[0])

    def project_dir(self, project_id: str) -> Path:
        self.project(project_id)
        return safe_path(self.root, f".research/projects/{project_id}")

    def artifacts(
        self,
        project_id: str,
        *,
        history: bool = False,
        source_record_ids: set[str] | frozenset[str] | None = None,
        _db: sqlite3.Connection | None = None,
        _file_hashes: dict[str, tuple[str | None, str | None]] | None = None,
    ) -> list[dict]:
        if _db is not None:
            items = [
                json.loads(r[0])
                for r in _db.execute(
                    "SELECT body FROM artifacts WHERE project=? ORDER BY rowid", (project_id,)
                )
            ]
        else:
            self.project(project_id)
            with self.db() as db:
                items = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT body FROM artifacts WHERE project=? ORDER BY rowid", (project_id,)
                    )
                ]
        if not history:
            items = [item for item in items if not item.get("superseded_by")]
        if source_record_ids is not None:
            items = [item for item in items if item.get("source_record_id") in source_record_ids]
        from ._source_storage import current_hash, is_blob

        for item in items:
            try:
                if _file_hashes is not None and not is_blob(item):
                    rel_path = item["path"]
                    cached = _file_hashes.get(rel_path)
                    if cached is None:
                        try:
                            observed = file_hash(safe_path(self.root, rel_path, exists=True))
                            cached = (observed, None)
                        except (WorkspaceError, OSError, TypeError, ValueError) as exc:
                            cached = (None, type(exc).__name__)
                        _file_hashes[rel_path] = cached
                    observed, err_name = cached
                    item["current"] = (err_name is None) and (observed == item["sha256"])
                else:
                    item["current"] = current_hash(self, item, _db=_db) == item["sha256"]
            except (WorkspaceError, OSError, KeyError, TypeError, ValueError):
                item["current"] = False
        return items

    def register_artifact(self, project_id: str, *, path: str, role: str, expected_sha256: str | None = None,
                          source_record_id: str | None = None, previous_main_id: str | None = None,
                          observed_sha256: str | None = None) -> dict:
        self.project(project_id)
        # Main-file updates reuse normal streaming registration on every platform.
        # The bounded captured-profile contract below is independent of this check.
        if previous_main_id is not None or observed_sha256 is not None:
            if (role != "main_manuscript" or not isinstance(previous_main_id, str) or not previous_main_id
                    or not isinstance(observed_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", observed_sha256)):
                raise WorkspaceError("Select a reviewed main manuscript version", "invalid_request")
        if role not in ROLES:
            raise WorkspaceError("Unsupported artifact role")
        if source_record_id is not None:
            if not isinstance(source_record_id, str) or not source_record_id or role != "evidence":
                raise WorkspaceError("Select an existing project source for evidence", "invalid_source")
            # Check selected identity before probing any caller path.
            with self.db() as db:
                source = db.execute("SELECT kind FROM records WHERE project=? AND id=?",
                                    (project_id, source_record_id)).fetchone()
            if not source or source[0] != "source":
                raise WorkspaceError("Evidence references an unknown project source", "invalid_source")
        target = safe_path(self.root, path, exists=True)
        if target.suffix.lower() not in SUPPORTED_ARTIFACT_EXTENSIONS:
            raise WorkspaceError("Unsupported research artifact format")
        if role in {"main_manuscript", "reviewer_response"} and target.suffix.lower() not in {".md", ".tex", ".docx"}:
            raise WorkspaceError("Editable manuscripts must be Word, LaTeX or Markdown")
        relative = target.relative_to(self.root).as_posix()
        if relative.startswith(".research/"):
            raise WorkspaceError("Internal state cannot be registered as research evidence")
        path_owner = None
        with self.db() as db:
            for row in db.execute("SELECT body FROM artifacts WHERE project=?", (project_id,)):
                previous = json.loads(row[0])
                owner = previous.get("source_record_id")
                if previous.get("path") == relative and owner is not None:
                    if not isinstance(owner, str) or not owner:
                        raise WorkspaceError("Existing evidence ownership is invalid", "invalid_source")
                    if path_owner not in {None, owner} or source_record_id not in {None, owner}:
                        raise WorkspaceError("Evidence is already bound to another source", "conflicting_source")
                    path_owner = owner
        if expected_sha256 is not None:
            # Only the opt-in captured-profile path needs bounded pinned reads;
            # generic existing artifact registration retains its old contract.
            from . import text_intake as local_files
            if not local_files.publication_supported():
                raise WorkspaceError("Safe captured-artifact registration unavailable", "unsupported_capability")
            with local_files._directory(self.root, Path(relative).parts[:-1], create=False, private=False) as directory:
                captured = local_files._read_file(directory, Path(relative).name, limit=4 * 1024 * 1024)
                if len(captured) > 4 * 1024 * 1024:
                    raise WorkspaceError("Captured artifact exceeds byte limit", "invalid_request")
                local_files._verify_location(self, Path(relative).parts[:-1], directory, private=False)
            observed_hash = hashlib.sha256(captured).hexdigest()
        else:
            observed_hash = file_hash(target)
        if observed_sha256 is not None and observed_hash != observed_sha256:
            raise WorkspaceError("Manuscript changed since the last check", "stale_input")
        item = {"id": uuid.uuid4().hex, "path": relative, "role": role, "sha256": observed_hash, "registered_at": now()}
        selected_owner = source_record_id if source_record_id is not None else path_owner
        if selected_owner is not None:
            item.update(project_id=project_id, source_record_id=selected_owner)
        if expected_sha256 is not None and item["sha256"] != expected_sha256:
            raise WorkspaceError("Artifact differs from the captured input", "stale_input")
        with self.db(write=True) as db:
            # Hashing occurs outside the write lock. Recheck every historical
            # owner after BEGIN IMMEDIATE, including rows superseded meanwhile.
            rows = [(row[0], json.loads(row[1])) for row in db.execute("SELECT id,body FROM artifacts WHERE project=?", (project_id,))]
            if previous_main_id is not None and not any(
                artifact_id == previous_main_id and previous.get("path") == relative
                and previous.get("role") == role and not previous.get("superseded_by")
                for artifact_id, previous in rows
            ):
                raise WorkspaceError("Main manuscript registration changed", "revision_conflict")
            for _, previous in rows:
                owner = previous.get("source_record_id")
                if previous.get("path") == relative and owner is not None:
                    if not isinstance(owner, str) or not owner:
                        raise WorkspaceError("Existing evidence ownership is invalid", "invalid_source")
                    if item.get("source_record_id") not in {None, owner}:
                        raise WorkspaceError("Evidence is already bound to another source", "conflicting_source")
                    item.update(project_id=project_id, source_record_id=owner)
            for artifact_id, previous in rows:
                if not previous.get("superseded_by") and (previous.get("path") == relative or (role == "main_manuscript" and previous["role"] == role)):
                    # A legacy generic replacement must not erase path ownership,
                    # including when the file bytes or artifact role changed.
                    if previous.get("path") == relative and previous.get("source_record_id") is not None:
                        owner = previous["source_record_id"]
                        if not isinstance(owner, str) or not owner:
                            raise WorkspaceError("Existing evidence ownership is invalid", "invalid_source")
                        if item.get("source_record_id") not in {None, owner}:
                            raise WorkspaceError("Evidence is already bound to another source", "conflicting_source")
                        if source_record_id is None:
                            item.update(project_id=project_id, source_record_id=owner)
                    if source_record_id is not None and previous.get("source_record_id") not in {None, source_record_id}:
                        raise WorkspaceError("Evidence is already bound to another source", "conflicting_source")
                    if previous.get("path") == relative and previous["sha256"] == item["sha256"] and previous["role"] == role:
                        if item.get("source_record_id") is not None and previous.get("source_record_id") is None:
                            previous.update(project_id=project_id, source_record_id=item["source_record_id"])
                            db.execute("UPDATE artifacts SET body=? WHERE id=?", (encoded(previous), artifact_id))
                        return {**previous, "current": True}
                    previous["superseded_by"] = item["id"]
                    db.execute("UPDATE artifacts SET body=? WHERE id=?", (encoded(previous), artifact_id))
            db.execute("INSERT INTO artifacts VALUES (?,?,?)", (item["id"], project_id, encoded(item)))
        return {**item, "current": True}

    def _records_from_db(self, db: sqlite3.Connection, project_id: str) -> list[dict]:
        return [
            {"id": r[0], "kind": r[1], "data": json.loads(r[2])}
            for r in db.execute(
                "SELECT id,kind,body FROM records WHERE project=? ORDER BY rowid",
                (project_id,),
            )
        ]

    def records(self, project_id: str) -> list[dict]:
        self.project(project_id)
        with self.db() as db:
            return self._records_from_db(db, project_id)

    _DOI_QUERY_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*|10\.)", re.IGNORECASE)
    _CJK_QUERY_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]")

    def search_records(
        self,
        project_id: str,
        query: str,
        *,
        kind: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """Search project records with DOI exact matching, CJK literal scan, or FTS5."""
        self.project(project_id)
        if not isinstance(query, str):
            raise WorkspaceError("Search query must be a string", "invalid_request")
        if kind is not None and (not isinstance(kind, str) or not kind.strip()):
            raise WorkspaceError("Record kind must be a non-empty string", "invalid_request")
        if type(limit) is not int or limit < 1:
            raise WorkspaceError("limit must be a positive integer", "invalid_request")
        cleaned = query.strip()
        if not cleaned:
            return []

        from research_hub.utils.doi import normalize_doi

        is_doi_query = bool(self._DOI_QUERY_RE.match(cleaned) and "/" in cleaned)
        norm_doi = normalize_doi(cleaned) if is_doi_query else ""
        if not (norm_doi.startswith("10.") and "/" in norm_doi):
            norm_doi = ""
        is_cjk_query = bool(self._CJK_QUERY_RE.search(cleaned))

        fts_query = "" if (norm_doi or is_cjk_query) else self._fts5_match_query(cleaned)
        rows: list[tuple[str, str, str]] = []
        used_fts = False
        with self.db() as db:
            has_fts = bool(
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='records_fts'"
                ).fetchone()
            )
            if has_fts and fts_query:
                try:
                    if kind is not None:
                        sql = (
                            "SELECT r.id, r.kind, r.body "
                            "FROM records_fts "
                            "JOIN records r ON r.rowid = records_fts.rowid "
                            "WHERE r.project=? AND r.kind=? AND records_fts MATCH ? "
                            "ORDER BY rank LIMIT ?"
                        )
                        params: tuple[object, ...] = (project_id, kind, fts_query, limit)
                    else:
                        sql = (
                            "SELECT r.id, r.kind, r.body "
                            "FROM records_fts "
                            "JOIN records r ON r.rowid = records_fts.rowid "
                            "WHERE r.project=? AND records_fts MATCH ? "
                            "ORDER BY rank LIMIT ?"
                        )
                        params = (project_id, fts_query, limit)
                    rows = [(r[0], r[1], r[2]) for r in db.execute(sql, params).fetchall()]
                    used_fts = True
                except sqlite3.OperationalError:
                    used_fts = False
            if not used_fts:
                if kind is not None:
                    cursor = db.execute(
                        "SELECT id, kind, body FROM records WHERE project=? AND kind=? ORDER BY rowid",
                        (project_id, kind),
                    )
                else:
                    cursor = db.execute(
                        "SELECT id, kind, body FROM records WHERE project=? ORDER BY rowid",
                        (project_id,),
                    )
                if norm_doi:
                    doi_boundary_re = re.compile(
                        rf"(?<![a-z0-9._/-]){re.escape(norm_doi)}(?![a-z0-9._/-])"
                    )
                    for r in cursor:
                        matched = False
                        try:
                            parsed = json.loads(r[2])
                        except (ValueError, TypeError):
                            parsed = None
                        if isinstance(parsed, dict):
                            rec_doi = normalize_doi(str(parsed.get("doi") or ""))
                            rec_loc = normalize_doi(str(parsed.get("locator") or ""))
                            matched = (rec_doi == norm_doi) or (rec_loc == norm_doi)
                            if not matched and r[1] not in {"source", "source_curation"}:
                                matched = bool(doi_boundary_re.search(r[2].casefold()))
                        else:
                            matched = bool(doi_boundary_re.search(r[2].casefold()))
                        if matched:
                            rows.append((r[0], r[1], r[2]))
                            if len(rows) >= limit:
                                break
                else:
                    needle = cleaned.casefold()
                    for r in cursor:
                        body_text = r[2]
                        matched = needle in body_text.casefold()
                        if not matched and "\\u" in body_text:
                            try:
                                matched = needle in encoded(json.loads(body_text)).casefold()
                            except (ValueError, TypeError):
                                matched = False
                        if matched:
                            rows.append((r[0], r[1], r[2]))
                            if len(rows) >= limit:
                                break
        from .native_summary import snapshot_records
        return snapshot_records([{"id": r[0], "kind": r[1], "data": json.loads(r[2])} for r in rows])

    def add_record(self, project_id: str, *, kind: str, data: dict) -> dict:
        self.project(project_id)
        if kind not in RECORD_FIELDS or not isinstance(data, dict):
            raise WorkspaceError("Unsupported record kind or payload")
        data = json.loads(encoded(data))
        for field in RECORD_FIELDS[kind]:
            if not isinstance(data.get(field), str) or not data[field].strip():
                raise WorkspaceError(f"{kind} requires nonempty {field}")
        if kind == "source":
            # Identity claims from callers are not verifier evidence.
            data["identity_status"] = "unverified"
            if "authors" in data and data["authors"] is not None:
                if isinstance(data["authors"], str):
                    cleaned_authors = _clean_list_field(data["authors"], name="authors", max_items=50, item_limit=200)
                    if cleaned_authors:
                        data["authors"] = cleaned_authors
                    else:
                        data.pop("authors", None)
                elif isinstance(data["authors"], list):
                    if all(isinstance(item, str) for item in data["authors"]):
                        cleaned_authors = _clean_list_field(data["authors"], name="authors", max_items=50, item_limit=200)
                        if cleaned_authors:
                            data["authors"] = cleaned_authors
                        else:
                            data.pop("authors", None)
                    elif any(not isinstance(item, (str, dict)) for item in data["authors"]):
                        raise WorkspaceError("authors must be a list of strings or author objects")
                else:
                    raise WorkspaceError("authors must be a string or list of authors")
            elif "authors" in data:
                data.pop("authors", None)
            if "year" in data and data["year"] is not None:
                cleaned_year = _clean_year_field(data["year"])
                if cleaned_year:
                    data["year"] = cleaned_year
                else:
                    data.pop("year", None)
            elif "year" in data:
                data.pop("year", None)
            if "tags" in data and data["tags"] is not None:
                cleaned_tags = _clean_tags_field(data["tags"], max_items=30, item_limit=80)
                if cleaned_tags:
                    data["tags"] = cleaned_tags
                else:
                    data.pop("tags", None)
            elif "tags" in data:
                data.pop("tags", None)
            if "reading_scope" in data and data["reading_scope"] is not None:
                cleaned_scope = _clean_text_field(data["reading_scope"], name="reading_scope", limit=200)
                if not cleaned_scope:
                    data.pop("reading_scope", None)
                else:
                    data["reading_scope"] = cleaned_scope
            elif "reading_scope" in data:
                data.pop("reading_scope", None)
        if kind == "source_curation":
            data = _validate_source_curation(data)
            if not any(r["id"] == data["source_id"] and r["kind"] == "source" for r in self.records(project_id)):
                raise WorkspaceError("Source curation references an unknown source")
        if kind == "claim":
            links = data.get("source_ids", [])
            all_project_records = self.records(project_id)
            sources = {r["id"] for r in all_project_records if r["kind"] == "source"}
            if not isinstance(links, list) or any(not isinstance(v, str) or v not in sources for v in links):
                raise WorkspaceError("Claim references an unknown source")
            analysis_links = data.get("analysis_ids", [])
            analyses = {r["id"] for r in all_project_records if r["kind"] == "analysis"}
            if not isinstance(analysis_links, list) or any(not isinstance(v, str) or v not in analyses for v in analysis_links):
                raise WorkspaceError("Claim references an unknown analysis record")
            run_ids = data.get("run_ids", [])
            if not isinstance(run_ids, list) or any(not isinstance(v, str) or not v.strip() for v in run_ids):
                raise WorkspaceError("Claim run_ids must be a list of non-empty strings")
            data.update(source_ids=links, verification_status="unverified", human_acceptance="pending")
            if "analysis_ids" in data:
                data["analysis_ids"] = analysis_links
            if "run_ids" in data:
                data["run_ids"] = [v.strip() for v in run_ids]
        if kind == "screening":
            if data["decision"] not in {"include", "exclude", "unscreened"}:
                raise WorkspaceError("Screening decision must be include, exclude, or unscreened")
            if not any(r["id"] == data["source_id"] and r["kind"] == "source" for r in self.records(project_id)):
                raise WorkspaceError("Screening references an unknown source")
        if kind == "review":
            if data["severity"] not in {"S0", "S1", "S2", "S3", "S4"}:
                raise WorkspaceError("Review severity must be S0–S4")
            data["status"] = "OPEN"
        record_id = uuid.uuid4().hex
        data["recorded_at"] = now()
        with self.db(write=True) as db:
            db.execute("INSERT INTO records VALUES (?,?,?,?)", (record_id, project_id, kind, encoded(data)))
        return {"id": record_id, "kind": kind, "data": data}

    def save_source_batch(self, project_id: str, *, kind: str, data: list) -> dict:
        """Atomically create/reuse exact native batch keys; never update sources."""
        from .source_handoff import (prepare_source_batch_write, plan_stored_source_batch,
            parse_stored_source_data, stored_source_identity, SourceBatchConflict,
            MAX_SOURCE_RECORD_BYTES, MAX_SOURCE_SNAPSHOT_BYTES, MAX_PREVIEW_ITEMS)
        incoming = prepare_source_batch_write(project_id, kind=kind, data=data)
        self.project(project_id)  # Read-only precheck: an unknown root is not initialized.
        requested = {(item["batch_id"], item["id"]) for item in incoming}
        try:
            with self.db(write=True) as db:
                if not db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                    raise WorkspaceError("Unknown project", "not_found")
                snapshot = []
                snapshot_bytes = 2  # JSON array brackets; commas are counted below.
                for row in db.execute("SELECT id,body FROM records WHERE project=? AND kind='source' ORDER BY rowid", (project_id,)):
                    try:
                        if isinstance(row[1], str) and len(row[1].encode("utf-8")) > MAX_SOURCE_RECORD_BYTES:
                            identity = stored_source_identity(row[1])
                            if identity is None or identity not in requested:
                                continue
                        stored = parse_stored_source_data(row[1])
                    except (ValueError, TypeError) as exc:
                        raise WorkspaceError("Stored source metadata is unavailable", "conflict") from exc
                    key = (stored.get("batch_id"), stored.get("id"))
                    if not all(isinstance(value, str) for value in key) or key not in requested:
                        continue  # Legacy unbatched records are not guessed to be a match.
                    record = {"id": row[0], "kind": "source", "project_id": project_id, "data": stored}
                    try:
                        snapshot_bytes += len(encoded(record).encode("utf-8")) + bool(snapshot)
                    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
                        raise WorkspaceError("Stored source metadata is unavailable", "conflict") from exc
                    if snapshot_bytes > MAX_SOURCE_SNAPSHOT_BYTES or len(snapshot) >= MAX_PREVIEW_ITEMS:
                        raise WorkspaceError("Stored source snapshot exceeds its bounded budget", "conflict")
                    snapshot.append(record)
                plan = plan_stored_source_batch(project_id, incoming, snapshot)
                if plan["preview"]["counts"]["conflict"]:
                    raise SourceBatchConflict(plan)
                existing = {record["id"]: record for record in snapshot}
                records, created = [], 0
                for item in plan["preview"]["plans"]:
                    if item["disposition"] == "exact-reuse":
                        previous = existing[item["record_id"]]
                        records.append({key: previous[key] for key in ("id", "kind", "data")})
                    else:
                        saved = {**item["data"], "recorded_at": now()}
                        record_id = uuid.uuid4().hex
                        db.execute("INSERT INTO records VALUES (?,?,?,?)", (record_id, project_id, "source", encoded(saved)))
                        records.append({"id": record_id, "kind": "source", "data": saved})
                        created += 1
        except SourceBatchConflict as exc:
            return {"ok": False, "code": "conflict", "error": str(exc), "batch": {
                "persisted": False, "counts": {"created": 0, "reused": 0,
                    "conflicts": exc.plan["preview"]["counts"]["conflict"]}, "plan": exc.plan["preview"]}}
        return {"ok": True, "batch": {"project_id": project_id, "persisted": True,
            "counts": {"created": created, "reused": len(records) - created, "conflicts": 0},
            "records": records, "identity_or_scientific_verification": "not-performed",
            "destination_writes": {"research-hub": "committed", "zotero": "not-performed",
                                   "obsidian": "not-performed", "notebooklm": "not-performed"}}}

    def _project_revision_from_db(self, db: sqlite3.Connection, project_id: str) -> str:
        proj_row = db.execute(
            "SELECT id,body FROM projects WHERE id=?",
            (project_id,),
        ).fetchone()
        if not proj_row:
            raise WorkspaceError("Unknown project", "not_found")
        records_rows = db.execute(
            "SELECT id,kind,body FROM records WHERE project=? ORDER BY rowid", (project_id,)
        ).fetchall()
        art_rows = db.execute(
            "SELECT id,body FROM artifacts WHERE project=? ORDER BY rowid", (project_id,)
        ).fetchall()
        has_deps = bool(
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='artifact_dependencies'"
            ).fetchone()
        )
        dep_rows = (
            db.execute(
                "SELECT id,upstream_kind,upstream_id,upstream_sha256,downstream_kind,downstream_id,relation,note FROM artifact_dependencies WHERE project=? ORDER BY rowid",
                (project_id,),
            ).fetchall()
            if has_deps
            else []
        )
        return digest(
            {
                "project": list(proj_row),
                "records": [list(r) for r in records_rows],
                "artifacts": [list(r) for r in art_rows],
                "dependencies": [list(r) for r in dep_rows],
            }
        )

    def project_revision(self, project_id: str) -> str:
        """Return a deterministic revision digest for optimistic locking."""
        self.project(project_id)
        with self.db() as db:
            return self._project_revision_from_db(db, project_id)

    def assert_revision(
        self, project_id: str, expected_revision: str | None, *, _db: sqlite3.Connection | None = None
    ) -> str:
        """Verify expected_revision against current project state when provided."""
        if _db is not None:
            current = self._project_revision_from_db(_db, project_id)
        else:
            current = self.project_revision(project_id)
        if expected_revision is not None:
            if not isinstance(expected_revision, str) or not expected_revision.strip():
                raise WorkspaceError("expected_revision must be a non-empty string", "invalid_request")
            if not hmac.compare_digest(current, expected_revision.strip()):
                raise WorkspaceError(
                    "Project revision mismatch; refresh before writing", "revision_conflict"
                )
        return current

    def add_records_batch(
        self,
        project_id: str,
        *,
        kind: str,
        items: list[dict],
        expected_revision: str | None = None,
    ) -> dict:
        """Atomically append 1..50 validated source_curation or screening records."""
        if kind not in {"source_curation", "screening"}:
            raise WorkspaceError(
                "Batch writes support only source_curation or screening", "invalid_request"
            )
        if not isinstance(items, list) or not (1 <= len(items) <= 50):
            raise WorkspaceError(
                "items must be a list of 1 to 50 records", "invalid_request"
            )
        self.project(project_id)
        with self.db(write=True) as db:
            self.assert_revision(project_id, expected_revision, _db=db)
            sources = {
                r[0]
                for r in db.execute(
                    "SELECT id FROM records WHERE project=? AND kind='source'", (project_id,)
                ).fetchall()
            }
            validated: list[dict] = []
            timestamp = now()
            for raw_item in items:
                if not isinstance(raw_item, dict):
                    raise WorkspaceError("Each batch item must be an object", "invalid_request")
                item = json.loads(encoded(raw_item))
                if kind == "source_curation":
                    cleaned = _validate_source_curation(item)
                    if cleaned["source_id"] not in sources:
                        raise WorkspaceError("Source curation references an unknown source", "invalid_request")
                else:
                    for req_field in RECORD_FIELDS["screening"]:
                        val = item.get(req_field)
                        if not isinstance(val, str) or not val.strip():
                            raise WorkspaceError(f"screening requires nonempty {req_field}", "invalid_request")
                    if item["decision"] not in {"include", "exclude", "unscreened"}:
                        raise WorkspaceError(
                            "Screening decision must be include, exclude, or unscreened", "invalid_request"
                        )
                    if item["source_id"] not in sources:
                        raise WorkspaceError("Screening references an unknown source", "invalid_request")
                    cleaned = item
                cleaned["recorded_at"] = timestamp
                validated.append(cleaned)

            created: list[dict] = []
            for cleaned in validated:
                record_id = uuid.uuid4().hex
                db.execute(
                    "INSERT INTO records VALUES (?,?,?,?)",
                    (record_id, project_id, kind, encoded(cleaned)),
                )
                created.append({"id": record_id, "kind": kind, "data": cleaned})
            new_revision = self._project_revision_from_db(db, project_id)
        return {
            "ok": True,
            "project_id": project_id,
            "kind": kind,
            "count": len(created),
            "records": created,
            "revision": new_revision,
        }

    def list_dependencies(self, project_id: str) -> list[dict]:
        """Return all persisted upstream-to-downstream dependency edges for a project."""
        self.project(project_id)
        with self.db() as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='artifact_dependencies'"
            ).fetchone():
                return []
            rows = db.execute(
                "SELECT id, project, upstream_kind, upstream_id, upstream_sha256, "
                "downstream_kind, downstream_id, relation, note, created_at "
                "FROM artifact_dependencies WHERE project=? ORDER BY rowid",
                (project_id,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "project_id": row["project"],
                "upstream_kind": row["upstream_kind"],
                "upstream_id": row["upstream_id"],
                "upstream_sha256": row["upstream_sha256"],
                "downstream_kind": row["downstream_kind"],
                "downstream_id": row["downstream_id"],
                "relation": row["relation"],
                "note": row["note"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def _validate_dependency_endpoint(
        self,
        project_id: str,
        kind: str,
        node_id: str,
        *,
        artifacts_by_id: dict[str, dict],
        records_by_kind: dict[str, dict[str, dict]],
        run_ids: set[str],
    ) -> str | None:
        from ._source_storage import current_hash
        if kind == "artifact":
            art = artifacts_by_id.get(node_id)
            if art is None:
                raise WorkspaceError(f"Dependency references unknown artifact {node_id!r}")
            return current_hash(self, art) if art.get("current") else art.get("sha256")
        if kind in {"source", "analysis", "claim"}:
            rec = records_by_kind.get(kind, {}).get(node_id)
            if rec is None:
                raise WorkspaceError(f"Dependency references unknown {kind} record {node_id!r}")
            if kind == "source":
                for art in artifacts_by_id.values():
                    if art.get("source_record_id") == node_id:
                        return current_hash(self, art) if art.get("current") else art.get("sha256")
                raw_sha = rec.get("data", {}).get("raw_sha256")
                return str(raw_sha) if isinstance(raw_sha, str) and raw_sha else None
            return digest(rec.get("data") or {})
        if kind in {"figure", "table", "manuscript"}:
            if node_id in artifacts_by_id:
                art = artifacts_by_id[node_id]
                return current_hash(self, art) if art.get("current") else art.get("sha256")
            if kind == "manuscript" and node_id in {"main_manuscript", "manuscript_state"}:
                state_path = safe_path(self.root, self.project_dir(project_id) / "manuscript_state.json")
                ms_art = next((a for a in artifacts_by_id.values() if a.get("role") == "main_manuscript"), None)
                if node_id == "manuscript_state":
                    if state_path.exists():
                        return file_hash(state_path)
                    if ms_art is not None:
                        return current_hash(self, ms_art) if ms_art.get("current") else ms_art.get("sha256")
                else:
                    if ms_art is not None:
                        return current_hash(self, ms_art) if ms_art.get("current") else ms_art.get("sha256")
                    if state_path.exists():
                        return file_hash(state_path)
            return None
        if kind == "run":
            if run_ids and node_id not in run_ids:
                raise WorkspaceError(f"Dependency references unknown run {node_id!r}")
            return None
        return None

    def add_dependency(
        self,
        project_id: str,
        *,
        upstream_kind: str,
        upstream_id: str,
        downstream_kind: str,
        downstream_id: str,
        relation: str = "derived_from",
        note: str = "",
    ) -> dict:
        """Persist an acyclic upstream->downstream dependency edge for staleness propagation."""
        self.project(project_id)
        ukind = _clean_text_field(upstream_kind, name="upstream_kind", limit=40)
        dkind = _clean_text_field(downstream_kind, name="downstream_kind", limit=40)
        uid = _clean_text_field(upstream_id, name="upstream_id", limit=256)
        did = _clean_text_field(downstream_id, name="downstream_id", limit=256)
        rel = _clean_text_field(relation, name="relation", limit=40)
        if note is not None and not isinstance(note, str):
            raise WorkspaceError("note must be valid UTF-8 text")
        clean_note = _clean_text_field(note or "", name="note", limit=512) if note else ""

        if not uid or not did:
            raise WorkspaceError("Dependency upstream_id and downstream_id must be non-empty")
        if ukind not in DEPENDENCY_NODE_KINDS or dkind not in DEPENDENCY_NODE_KINDS:
            raise WorkspaceError(
                f"Dependency node kind must be one of {sorted(DEPENDENCY_NODE_KINDS)}"
            )
        if rel not in DEPENDENCY_RELATIONS:
            raise WorkspaceError(f"Dependency relation must be one of {sorted(DEPENDENCY_RELATIONS)}")
        if (ukind, uid) == (dkind, did):
            raise WorkspaceError("Self-dependency is not allowed", "conflict")

        arts = self.artifacts(project_id)
        artifacts_by_id = {str(a["id"]): a for a in arts if a.get("id")}
        recs = self.records(project_id)
        records_by_kind: dict[str, dict[str, dict]] = {}
        for r in recs:
            records_by_kind.setdefault(str(r.get("kind") or ""), {})[str(r["id"])] = r
        from research_hub.run_provenance import load_run_receipts
        ws_root = getattr(self, "raw_root", self.root)
        run_ids = {
            str(r.get("run_id"))
            for r in load_run_receipts(ws_root, project_id=project_id)
            if isinstance(r, dict) and r.get("run_id")
        } | set(records_by_kind.get("run_receipt", {}))

        upstream_sha = self._validate_dependency_endpoint(
            project_id,
            ukind,
            uid,
            artifacts_by_id=artifacts_by_id,
            records_by_kind=records_by_kind,
            run_ids=run_ids,
        )
        self._validate_dependency_endpoint(
            project_id,
            dkind,
            did,
            artifacts_by_id=artifacts_by_id,
            records_by_kind=records_by_kind,
            run_ids=run_ids,
        )

        dep_id = uuid.uuid4().hex
        created_at = now()
        with self.db(write=True) as db:
            rows = db.execute(
                "SELECT id, project, upstream_kind, upstream_id, upstream_sha256, downstream_kind, downstream_id, relation, note, created_at "
                "FROM artifact_dependencies WHERE project=? ORDER BY created_at ASC, id ASC",
                (project_id,),
            ).fetchall()
            adj: dict[tuple[str, str], list[tuple[str, str]]] = {}
            for row in rows:
                if (
                    row["upstream_kind"],
                    row["upstream_id"],
                    row["downstream_kind"],
                    row["downstream_id"],
                    row["relation"],
                ) == (ukind, uid, dkind, did, rel):
                    raise WorkspaceError("Dependency edge already exists", "conflict")
                adj.setdefault((row["upstream_kind"], row["upstream_id"]), []).append(
                    (row["downstream_kind"], row["downstream_id"])
                )

            # Reject cycles under the BEGIN IMMEDIATE write lock so concurrent inserts stay acyclic.
            stack = [(dkind, did)]
            seen: set[tuple[str, str]] = set()
            while stack:
                node = stack.pop()
                if node == (ukind, uid):
                    raise WorkspaceError("Dependency cycle detected", "conflict")
                if node in seen:
                    continue
                seen.add(node)
                stack.extend(adj.get(node, ()))

            db.execute(
                "INSERT INTO artifact_dependencies VALUES (?,?,?,?,?,?,?,?,?,?)",
                (dep_id, project_id, ukind, uid, upstream_sha, dkind, did, rel, clean_note, created_at),
            )
        return {
            "id": dep_id,
            "project_id": project_id,
            "upstream_kind": ukind,
            "upstream_id": uid,
            "upstream_sha256": upstream_sha,
            "downstream_kind": dkind,
            "downstream_id": did,
            "relation": rel,
            "note": clean_note,
            "created_at": created_at,
        }

    def remove_dependency(self, project_id: str, dependency_id: str) -> dict:
        """Delete a persisted artifact_dependencies row by id within the project."""
        self.project(project_id)
        with self.db(write=True) as db:
            cur = db.execute(
                "DELETE FROM artifact_dependencies WHERE project=? AND id=?",
                (project_id, dependency_id),
            )
            if cur.rowcount == 0:
                raise WorkspaceError(f"Unknown dependency {dependency_id!r}", "not_found")
        return {"ok": True, "deleted_id": dependency_id}

    def relink_dependency(self, project_id: str, dependency_id: str) -> dict:
        """Relink a dependency edge to its latest non-superseded upstream artifact or verified hash."""
        from ._source_storage import current_hash, is_blob

        self.project(project_id)
        if not isinstance(dependency_id, str) or not dependency_id.strip():
            raise WorkspaceError("dependency_id is required", "invalid_request")
        dep_id = dependency_id.strip()

        with self.db(write=True) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='artifact_dependencies'"
            ).fetchone():
                raise WorkspaceError(f"Unknown dependency {dep_id!r}", "not_found")
            row = db.execute(
                "SELECT id, project, upstream_kind, upstream_id, upstream_sha256, "
                "downstream_kind, downstream_id, relation, note, created_at "
                "FROM artifact_dependencies WHERE project=? AND id=?",
                (project_id, dep_id),
            ).fetchone()
            if row is None:
                raise WorkspaceError(f"Unknown dependency {dep_id!r}", "not_found")

            ukind = row["upstream_kind"]
            uid = row["upstream_id"]
            recorded_sha = row["upstream_sha256"]
            dkind = row["downstream_kind"]
            did = row["downstream_id"]
            rel = row["relation"]

            art_rows = db.execute(
                "SELECT id, body FROM artifacts WHERE project=? ORDER BY rowid",
                (project_id,),
            ).fetchall()
            artifacts_by_id = {r["id"]: json.loads(r["body"]) for r in art_rows}

            new_uid = uid
            new_sha = recorded_sha

            if ukind in {"artifact", "figure", "table", "manuscript"} and uid in artifacts_by_id:
                target_id = uid
                visited = {target_id}
                while True:
                    art = artifacts_by_id.get(target_id)
                    if art is None:
                        raise WorkspaceError(
                            f"Dependency references missing artifact {target_id!r}",
                            "not_found",
                        )
                    next_id = art.get("superseded_by")
                    if not next_id:
                        break
                    if not isinstance(next_id, str) or next_id in visited:
                        raise WorkspaceError("Artifact superseded_by cycle detected", "conflict")
                    visited.add(next_id)
                    target_id = next_id

                target_art = artifacts_by_id[target_id]
                if not is_blob(target_art):
                    safe_path(self.root, target_art["path"], exists=True)
                verified_sha = current_hash(self, target_art)
                new_uid = target_id
                new_sha = verified_sha
            elif ukind == "manuscript" and uid in {"main_manuscript", "manuscript_state"}:
                state_path = safe_path(self.root, self.project_dir(project_id) / "manuscript_state.json")
                ms_art = next(
                    (
                        a
                        for a in artifacts_by_id.values()
                        if not a.get("superseded_by") and a.get("role") == "main_manuscript"
                    ),
                    None,
                )
                if uid == "manuscript_state":
                    if state_path.exists():
                        new_sha = file_hash(state_path)
                    elif ms_art is not None:
                        if not is_blob(ms_art):
                            safe_path(self.root, ms_art["path"], exists=True)
                        new_sha = current_hash(self, ms_art)
                else:
                    if ms_art is not None:
                        if not is_blob(ms_art):
                            safe_path(self.root, ms_art["path"], exists=True)
                        new_sha = current_hash(self, ms_art)
                    elif state_path.exists():
                        new_sha = file_hash(state_path)
            elif ukind == "source":
                recs = self._records_from_db(db, project_id)
                rec = next((r for r in recs if r.get("kind") == "source" and r.get("id") == uid), None)
                if rec is None:
                    raise WorkspaceError(f"Dependency references unknown source record {uid!r}", "not_found")
                linked_art = next(
                    (
                        a
                        for a in artifacts_by_id.values()
                        if not a.get("superseded_by") and a.get("source_record_id") == uid
                    ),
                    None,
                )
                if linked_art is not None:
                    if not is_blob(linked_art):
                        safe_path(self.root, linked_art["path"], exists=True)
                    new_sha = current_hash(self, linked_art)
                else:
                    raw_sha = (rec.get("data") or {}).get("raw_sha256") if isinstance(rec.get("data"), dict) else None
                    new_sha = str(raw_sha) if isinstance(raw_sha, str) and raw_sha else None
            elif ukind == "analysis":
                recs = self._records_from_db(db, project_id)
                rec = next((r for r in recs if r.get("kind") == "analysis" and r.get("id") == uid), None)
                if rec is None:
                    raise WorkspaceError(f"Dependency references unknown analysis record {uid!r}", "not_found")
                new_sha = digest(rec.get("data") or {})
            elif ukind in {"artifact", "figure", "table", "manuscript"}:
                raise WorkspaceError(f"Dependency references unknown {ukind} {uid!r}", "not_found")

            if (ukind, new_uid) == (dkind, did):
                raise WorkspaceError("Self-dependency is not allowed", "conflict")

            if new_uid != uid:
                all_edges = db.execute(
                    "SELECT id, upstream_kind, upstream_id, downstream_kind, downstream_id, relation "
                    "FROM artifact_dependencies WHERE project=?",
                    (project_id,),
                ).fetchall()
                adj: dict[tuple[str, str], list[tuple[str, str]]] = {}
                for edge_row in all_edges:
                    if edge_row["id"] == dep_id:
                        continue
                    if (
                        edge_row["upstream_kind"],
                        edge_row["upstream_id"],
                        edge_row["downstream_kind"],
                        edge_row["downstream_id"],
                        edge_row["relation"],
                    ) == (ukind, new_uid, dkind, did, rel):
                        raise WorkspaceError("Dependency edge already exists", "conflict")
                    adj.setdefault((edge_row["upstream_kind"], edge_row["upstream_id"]), []).append(
                        (edge_row["downstream_kind"], edge_row["downstream_id"])
                    )
                stack = [(dkind, did)]
                seen_nodes: set[tuple[str, str]] = set()
                while stack:
                    node = stack.pop()
                    if node == (ukind, new_uid):
                        raise WorkspaceError("Dependency cycle detected", "conflict")
                    if node in seen_nodes:
                        continue
                    seen_nodes.add(node)
                    stack.extend(adj.get(node, ()))

            relinked = new_uid != uid
            hash_updated = new_sha != recorded_sha
            if relinked or hash_updated:
                db.execute(
                    "UPDATE artifact_dependencies SET upstream_id=?, upstream_sha256=? WHERE project=? AND id=?",
                    (new_uid, new_sha, project_id, dep_id),
                )
            updated_dep = {
                "id": row["id"],
                "project_id": row["project"],
                "upstream_kind": ukind,
                "upstream_id": new_uid,
                "upstream_sha256": new_sha,
                "downstream_kind": dkind,
                "downstream_id": did,
                "relation": rel,
                "note": row["note"],
                "created_at": row["created_at"],
            }

        impact = self.compute_stale_impact(project_id)
        stale_nodes = impact.get("stale_nodes") or []
        up_node = next((n for n in stale_nodes if n.get("kind") == ukind and n.get("id") == new_uid), None)
        remaining_stale_reasons: list[str] = list(up_node.get("triggers") or []) if up_node else []
        if ukind in {"artifact", "figure", "table", "manuscript"} and new_uid in artifacts_by_id:
            owner_sid = artifacts_by_id[new_uid].get("source_record_id")
            if isinstance(owner_sid, str) and owner_sid:
                src_node = next(
                    (n for n in stale_nodes if n.get("kind") == "source" and n.get("id") == owner_sid),
                    None,
                )
                for trig in (src_node.get("triggers") or []) if src_node else ():
                    if trig == "upstream_archived" and trig not in remaining_stale_reasons:
                        remaining_stale_reasons.append(trig)

        if relinked or hash_updated:
            noop_reason = None
        elif "upstream_archived" in remaining_stale_reasons:
            noop_reason = "upstream_archived"
        elif ukind in {"claim", "run"}:
            noop_reason = ukind
        elif remaining_stale_reasons:
            noop_reason = remaining_stale_reasons[0]
        else:
            noop_reason = "already_current"

        return {
            "ok": True,
            "dependency": updated_dep,
            "relinked": relinked,
            "hash_updated": hash_updated,
            "noop_reason": noop_reason,
            "remaining_stale_reasons": remaining_stale_reasons,
            "previous_upstream_id": uid,
            "previous_upstream_sha256": recorded_sha,
        }

    def compute_stale_impact(
        self,
        project_id: str,
        *,
        artifacts: list[dict] | None = None,
        records: list[dict] | None = None,
        curated_sources: list[dict] | None = None,
        run_verification: dict | None = None,
        manuscript_state: dict | None = None,
        alignment_stale: bool | None = None,
        dependencies: list[dict] | None = None,
        file_hashes: dict[str, tuple[str | None, str | None]] | None = None,
    ) -> dict:
        """Propagate staleness across explicit dependencies, claims, artifacts, runs, and manuscript."""
        from collections import deque
        from ._source_storage import current_hash, is_blob

        deps = dependencies if dependencies is not None else self.list_dependencies(project_id)
        if artifacts is None:
            all_arts = self.artifacts(project_id, history=True, _file_hashes=file_hashes)
            arts = [a for a in all_arts if not a.get("superseded_by")]
        else:
            arts = artifacts
            active_art_ids = {str(a["id"]) for a in arts if a.get("id")}
            needs_history = any(
                e["upstream_kind"] in {"artifact", "figure", "table", "manuscript"}
                and e["upstream_id"] not in active_art_ids
                for e in deps
            )
            all_arts = self.artifacts(project_id, history=True, _file_hashes=file_hashes) if needs_history else arts
        recs = records if records is not None else self.records(project_id)
        if curated_sources is None:
            from .stage_gates import _apply_source_curations

            curated_sources = _apply_source_curations(recs)
        archived_source_ids = {
            str(s["id"])
            for s in curated_sources
            if s.get("id") and isinstance(s.get("data"), dict) and s["data"].get("archived") is True
        }

        if run_verification is None:
            from research_hub.run_provenance import verify_run_receipts
            try:
                run_verification = verify_run_receipts(getattr(self, "raw_root", self.root), project_id=project_id, strict=True)
            except ValueError as exc:
                raise WorkspaceError(str(exc), "unsafe_path") from exc

        proj_dir = safe_path(self.root, f".research/projects/{project_id}")
        if alignment_stale is None:
            state = manuscript_state
            if state is None:
                state_path = safe_path(self.root, proj_dir / "manuscript_state.json")
                if state_path.exists():
                    try:
                        state = json.loads(state_path.read_text(encoding="utf-8"))
                    except (OSError, UnicodeError, json.JSONDecodeError):
                        state = None
                        alignment_stale = True
            if alignment_stale is None and state is not None:
                from .writing import check_alignment
                try:
                    check_alignment(self, project_id, state)
                    alignment_stale = False
                except (WorkspaceError, TypeError, KeyError, AttributeError):
                    alignment_stale = True
            elif alignment_stale is None:
                alignment_stale = False

        all_artifacts_by_id = {str(a["id"]): a for a in all_arts if a.get("id")}
        sources_by_id = {str(r["id"]): r for r in recs if r.get("kind") == "source" and r.get("id")}
        analyses_by_id = {str(r["id"]): r for r in recs if r.get("kind") == "analysis" and r.get("id")}
        claims = [r for r in recs if r.get("kind") == "claim" and r.get("id")]

        adj: dict[tuple[str, str], list[tuple[tuple[str, str], str]]] = {}

        def _link(up: tuple[str, str], down: tuple[str, str], reason: str) -> None:
            adj.setdefault(up, []).append((down, reason))

        def _safe_current_hash(art: dict) -> str | None:
            try:
                if file_hashes is not None and not is_blob(art):
                    rel_path = art["path"]
                    cached = file_hashes.get(rel_path)
                    if cached is None:
                        try:
                            observed = file_hash(safe_path(self.root, rel_path, exists=True))
                            cached = (observed, None)
                        except (WorkspaceError, OSError, TypeError, ValueError) as exc:
                            cached = (None, type(exc).__name__)
                        file_hashes[rel_path] = cached
                    observed, err_name = cached
                    return observed if err_name is None else None
                return current_hash(self, art)
            except (WorkspaceError, OSError, KeyError, TypeError, ValueError):
                return None

        # Direct stale seeds
        seeds: dict[tuple[str, str], list[str]] = {}

        def _seed(node: tuple[str, str], reason: str) -> None:
            seeds.setdefault(node, [])
            if reason not in seeds[node]:
                seeds[node].append(reason)

        for a in arts:
            aid = str(a.get("id") or "")
            if not aid:
                continue
            sid = a.get("source_record_id")
            if isinstance(sid, str) and sid in sources_by_id:
                _link(("source", sid), ("artifact", aid), "source_artifact")
                if sid in archived_source_ids:
                    _seed(("source", sid), "upstream_archived")
                if not a.get("current"):
                    _seed(("source", sid), "evidence_artifact_stale")
            role = a.get("role")
            if role in {"figure", "table", "main_manuscript"}:
                down_kind = "manuscript" if role == "main_manuscript" else str(role)
                alias_reason = f"artifact_role:{role}"
                _link(("artifact", aid), (down_kind, aid), alias_reason)
                _link((down_kind, aid), ("artifact", aid), alias_reason)
                if role == "main_manuscript":
                    _link(("artifact", aid), ("manuscript", "main_manuscript"), alias_reason)
                    _link(("manuscript", "main_manuscript"), ("artifact", aid), alias_reason)
                    _link((down_kind, aid), ("manuscript", "main_manuscript"), alias_reason)
                    _link(("manuscript", "main_manuscript"), (down_kind, aid), alias_reason)
            if not a.get("current"):
                _seed(("artifact", aid), "artifact_modified_or_missing")
            if a.get("superseded_by"):
                _seed(("artifact", aid), f"superseded_by:{a['superseded_by']}")

        for c in claims:
            cid = str(c["id"])
            cdata = c.get("data") if isinstance(c.get("data"), dict) else {}
            raw_sids = cdata.get("source_ids")
            if isinstance(raw_sids, list):
                for sid in raw_sids:
                    if isinstance(sid, str) and sid:
                        _link(("source", sid), ("claim", cid), "claim_source")
                        if sid in archived_source_ids:
                            _seed(("source", sid), "upstream_archived")
            raw_aids = cdata.get("analysis_ids")
            if isinstance(raw_aids, list):
                for aid in raw_aids:
                    if isinstance(aid, str) and aid:
                        _link(("analysis", aid), ("claim", cid), "claim_analysis")
            raw_rids = cdata.get("run_ids")
            if isinstance(raw_rids, list):
                for rid in raw_rids:
                    if isinstance(rid, str) and rid.strip():
                        _link(("run", rid.strip()), ("claim", cid), "claim_run")

        failed_runs = set(run_verification.get("failed_run_ids") or [])
        warned_runs = set(run_verification.get("warned_run_ids") or [])
        for rid in sorted(failed_runs | warned_runs):
            _seed(("run", str(rid)), "run_failed_or_warned")

        if alignment_stale:
            _seed(("manuscript", "manuscript_state"), "manuscript_alignment_stale")

        for edge in deps:
            up = (edge["upstream_kind"], edge["upstream_id"])
            down = (edge["downstream_kind"], edge["downstream_id"])
            _link(up, down, f"{edge['relation']}:{edge['upstream_kind']}:{edge['upstream_id']}")
            if up[0] == "source" and up[1] in archived_source_ids:
                _seed(up, "upstream_archived")
            recorded_sha = edge.get("upstream_sha256")
            if up[0] in {"artifact", "figure", "table", "manuscript"} and up[1] in all_artifacts_by_id:
                art = all_artifacts_by_id[up[1]]
                if art.get("superseded_by"):
                    _seed(up, f"upstream_superseded:{art['superseded_by']}")
                elif not art.get("current"):
                    _seed(up, "upstream_artifact_stale")
                elif recorded_sha:
                    live_sha = _safe_current_hash(art)
                    if live_sha is None or live_sha != recorded_sha:
                        _seed(up, "upstream_hash_changed")
            elif recorded_sha and up[0] == "source" and up[1] in sources_by_id:
                rec = sources_by_id[up[1]]
                linked_art = next((a for a in arts if a.get("source_record_id") == up[1]), None)
                if linked_art is not None:
                    live_sha = _safe_current_hash(linked_art)
                else:
                    raw_sha = (rec.get("data") or {}).get("raw_sha256") if isinstance(rec.get("data"), dict) else None
                    live_sha = str(raw_sha) if isinstance(raw_sha, str) and raw_sha else None
                if live_sha is None or live_sha != recorded_sha:
                    _seed(up, "upstream_source_changed")
            elif recorded_sha and up[0] == "analysis" and up[1] in analyses_by_id:
                rec = analyses_by_id[up[1]]
                live_sha = digest(rec.get("data") or {})
                if live_sha != recorded_sha:
                    _seed(up, "upstream_record_changed")
            elif recorded_sha and up[0] == "manuscript" and up[1] in {"main_manuscript", "manuscript_state"}:
                live_sha = None
                try:
                    ms_state_rel = f".research/projects/{project_id}/manuscript_state.json"
                    ms_state_path = safe_path(self.root, ms_state_rel)
                    ms_art = next((a for a in arts if a.get("role") == "main_manuscript"), None)
                    def _ms_state_hash() -> str | None:
                        if file_hashes is not None:
                            cached = file_hashes.get(ms_state_rel)
                            if cached is None:
                                try:
                                    cached = (file_hash(safe_path(self.root, ms_state_rel, exists=True)), None)
                                except (WorkspaceError, OSError, TypeError, ValueError) as exc:
                                    cached = (None, type(exc).__name__)
                                file_hashes[ms_state_rel] = cached
                            return cached[0] if cached[1] is None else None
                        return file_hash(ms_state_path) if ms_state_path.exists() else None
                    if up[1] == "manuscript_state":
                        if ms_state_path.exists():
                            live_sha = _ms_state_hash()
                        elif ms_art is not None:
                            live_sha = _safe_current_hash(ms_art)
                    else:
                        if ms_art is not None:
                            live_sha = _safe_current_hash(ms_art)
                        elif ms_state_path.exists():
                            live_sha = _ms_state_hash()
                except (WorkspaceError, OSError):
                    live_sha = None
                if live_sha is None or live_sha != recorded_sha:
                    _seed(up, "upstream_manuscript_changed")

        # BFS transitive propagation from direct seeds
        stale_info: dict[tuple[str, str], dict] = {}
        queue: deque[tuple[str, str]] = deque()
        for node, reasons in sorted(seeds.items()):
            stale_info[node] = {"kind": node[0], "id": node[1], "status": "stale_needs_review", "direct": True, "triggers": list(reasons)}
            queue.append(node)

        while queue:
            cur = queue.popleft()
            for nxt, reason in adj.get(cur, ()):
                entry = stale_info.get(nxt)
                if entry is None:
                    stale_info[nxt] = {
                        "kind": nxt[0],
                        "id": nxt[1],
                        "status": "stale_needs_review",
                        "direct": False,
                        "triggers": [reason],
                    }
                    queue.append(nxt)
                elif reason not in entry["triggers"]:
                    entry["triggers"].append(reason)

        stale_nodes = sorted(stale_info.values(), key=lambda n: (n["kind"], n["id"]))
        stale_artifact_ids = sorted({n["id"] for n in stale_nodes if n["kind"] == "artifact"})
        stale_claim_ids = sorted({n["id"] for n in stale_nodes if n["kind"] == "claim"})
        stale_figure_ids = sorted({n["id"] for n in stale_nodes if n["kind"] in {"figure", "table"}})
        stale_manuscript_ids = sorted({n["id"] for n in stale_nodes if n["kind"] == "manuscript"})

        return {
            "dependency_count": len(deps),
            "has_stale": bool(stale_nodes),
            "stale_count": len(stale_nodes),
            "stale_nodes": stale_nodes,
            "stale_artifact_ids": stale_artifact_ids,
            "stale_claim_ids": stale_claim_ids,
            "stale_figure_ids": stale_figure_ids,
            "stale_manuscript_ids": stale_manuscript_ids,
            "dependencies_digest": digest(deps),
        }

    def snapshot(self, project_id: str, *, include_claim_reviews: bool = False) -> dict:
        from .tasks import TaskService
        from ._source_storage import reference as storage_reference
        from .actions import ActionService
        from research_hub.run_provenance import verify_run_receipts
        from .stage_gates import _apply_source_curations, assess_project_gates
        from .native_summary import project_records, snapshot_records

        file_hashes: dict[str, tuple[str | None, str | None]] = {}
        with self.db() as db:
            db.execute("BEGIN DEFERRED")
            try:
                proj_row = db.execute("SELECT body FROM projects WHERE id=?", (project_id,)).fetchone()
                if proj_row is None:
                    raise WorkspaceError("Unknown project", "not_found")
                project = json.loads(proj_row[0])
                multi_project = (db.execute("SELECT COUNT(*) FROM projects").fetchone()[0] or 0) > 1
                artifacts = self.artifacts(project_id, _db=db, _file_hashes=file_hashes)
                records = self._records_from_db(db, project_id)
                revision = self._project_revision_from_db(db, project_id)
                if include_claim_reviews:
                    from .claim_reviews import latest_reviews, public_reviews
                    reviews = latest_reviews(db, project_id)
                actions = [
                    ActionService.redact_action_for_read(json.loads(r[0]))
                    for r in db.execute("SELECT body FROM actions WHERE project=? ORDER BY rowid DESC", (project_id,))
                ]
                has_deps = bool(
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='artifact_dependencies'"
                    ).fetchone()
                )
                dependencies = (
                    [
                        {
                            "id": row["id"],
                            "project_id": row["project"],
                            "upstream_kind": row["upstream_kind"],
                            "upstream_id": row["upstream_id"],
                            "upstream_sha256": row["upstream_sha256"],
                            "downstream_kind": row["downstream_kind"],
                            "downstream_id": row["downstream_id"],
                            "relation": row["relation"],
                            "note": row["note"],
                            "created_at": row["created_at"],
                        }
                        for row in db.execute(
                            "SELECT id, project, upstream_kind, upstream_id, upstream_sha256, "
                            "downstream_kind, downstream_id, relation, note, created_at "
                            "FROM artifact_dependencies WHERE project=? ORDER BY rowid",
                            (project_id,),
                        ).fetchall()
                    ]
                    if has_deps
                    else []
                )
                raw_tasks = [
                    json.loads(row[0])
                    for row in db.execute("SELECT body FROM tasks WHERE project=? ORDER BY rowid DESC", (project_id,))
                ]
            finally:
                if db.in_transaction:
                    db.rollback()

        proj_dir = safe_path(self.root, f".research/projects/{project_id}")
        state_path = safe_path(self.root, proj_dir / "manuscript_state.json")
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else None
        workflow_path = safe_path(self.root, proj_dir / "workflow_state.yml")
        workflow = None
        if workflow_path.exists():
            from research_hub.workflow_runtime import load_state
            workflow = load_state(workflow_path)
        warnings = [f"Source changed or unavailable: {storage_reference(a)}" for a in artifacts if not a["current"]]
        alignment_stale = False
        if state is None:
            warnings.append("Bind the public writing adapter to initialize manuscript authority; no manuscript checks have passed yet.")
        else:
            from .writing import check_alignment
            try:
                check_alignment(self, project_id, state)
            except (WorkspaceError, TypeError, KeyError, AttributeError) as exc:
                alignment_stale = True
                warnings.append(f"Manuscript authority needs review: {exc}")
        paper_authority = resolve_project_paper_authority(
            self.root,
            project_id,
            project_meta=project,
            multi_project=multi_project,
        )
        if paper_authority.get("warning"):
            warnings.append(paper_authority["warning"])

        try:
            run_verification = verify_run_receipts(
                getattr(self, "raw_root", self.root), project_id=project_id, strict=True
            )
        except ValueError as exc:
            raise WorkspaceError(str(exc), "unsafe_path") from exc

        curated_sources = _apply_source_curations(records)
        stale_impact = self.compute_stale_impact(
            project_id,
            artifacts=artifacts,
            records=records,
            curated_sources=curated_sources,
            run_verification=run_verification,
            manuscript_state=state,
            alignment_stale=alignment_stale,
            dependencies=dependencies,
            file_hashes=file_hashes,
        )
        if stale_impact["has_stale"]:
            warnings.append(
                f"Downstream items need review: {stale_impact['stale_count']} affected item(s) require re-check."
            )
        stage_gates = assess_project_gates(
            self,
            project_id,
            records=records,
            artifacts=artifacts,
            curated_sources=curated_sources,
            run_verification=run_verification,
        )
        preloaded_tasks = {
            "project_id": project_id,
            "artifacts": artifacts,
            "records": records,
            "projected_records": project_records(records),
            "file_hashes": file_hashes,
        }
        task_service = TaskService(self)
        tasks_out = [
            {**t, "input_hash": digest(t["request"])}
            if isinstance(t.get("request"), dict) and "input_hash" not in t
            else t
            for t in (
                task_service._with_freshness(raw_task, _preloaded=preloaded_tasks)
                for raw_task in raw_tasks
            )
        ]
        review_fields = {}
        snapshot_artifacts = artifacts
        if include_claim_reviews:
            review_fields["claim_reviews"] = public_reviews(
                project_id, reviews, records, curated_sources, artifacts, stale_impact)
            # The web view needs the exact bytes observed at the freshness check.
            # Keep that transient value out of storage, revision and decision inputs.
            snapshot_artifacts = [
                {**item, "observed_sha256": file_hashes.get(item.get("path"), (None, None))[0]}
                if item.get("role") == "main_manuscript" else item
                for item in artifacts
            ]
        return {"ok": True, "project": project, "revision": revision, "artifacts": snapshot_artifacts, "records": snapshot_records(records), "actions": actions,
                **review_fields,
                "tasks": tasks_out, "manuscript": state, "workflow": workflow,
                "paper_authority": paper_authority,
                "stale_impact": stale_impact,
                "stage_gates": stage_gates,
                "decision_preview": build_decision_preview(
                    self,
                    project_id,
                    project=project,
                    workflow=workflow,
                    artifacts=artifacts,
                    records=records,
                    curated_sources=curated_sources,
                    run_verification=run_verification,
                    stale_impact=stale_impact,
                    stage_gates=stage_gates,
                ),
                "warnings": warnings}


def build_decision_preview(
    workspace: Workspace,
    project_id: str,
    *,
    project: dict | None = None,
    workflow: dict | None = None,
    artifacts: list[dict] | None = None,
    records: list[dict] | None = None,
    curated_sources: list[dict] | None = None,
    run_verification: dict | None = None,
    stale_impact: dict | None = None,
    stage_gates: dict | None = None,
) -> dict:
    """Tier C human-oriented decision preview showing plain readiness, trial counts, and affected claims."""
    from research_hub.design_brief import check_design_brief_readiness
    from research_hub.run_provenance import verify_run_receipts

    proj = project or workspace.project(project_id)
    proj_dir = safe_path(workspace.root, f".research/projects/{project_id}")
    brief_path = safe_path(workspace.root, proj_dir / "design_brief.md")
    brief_warnings: list[str] = []
    try:
        brief_info = check_design_brief_readiness(brief_path, target_stage="confirmatory")
        if not brief_info["exists"]:
            readiness_level = "missing"
        elif brief_info["ready_for_confirmatory"]:
            readiness_level = "confirmatory_ready"
        elif not brief_info["blocking_reasons"] or all("§§" in r or "§3" in r or "§4" in r or "Falsification" in r for r in brief_info["blocking_reasons"]):
            # Check scaffold readiness separately so plain state distinguishes draft vs scaffold vs confirmatory
            scaffold_info = check_design_brief_readiness(brief_path, target_stage="scaffold")
            readiness_level = "scaffold_ready" if scaffold_info["ready_for_downstream"] else "draft"
        else:
            readiness_level = "draft"
    except (OSError, UnicodeError) as exc:
        brief_info = {"exists": True, "ready_for_confirmatory": False, "sharpened_rq": ""}
        readiness_level = "unavailable"
        brief_warnings.append(f"design_brief.md is unreadable ({type(exc).__name__})")

    if run_verification is None:
        try:
            run_verification = verify_run_receipts(getattr(workspace, "raw_root", workspace.root), project_id=project_id, strict=True)
        except ValueError as exc:
            raise WorkspaceError(str(exc), "unsafe_path") from exc
    trial_summary = run_verification["trial_ledger"]
    receipts_for_outputs = run_verification["receipts"]
    failed_run_ids = set(run_verification.get("failed_run_ids") or [])
    has_completed_run_outputs = any(
        isinstance(r, dict)
        and not r.get("_corrupt")
        and r.get("run_id") not in failed_run_ids
        and isinstance(r.get("execution"), dict)
        and r["execution"].get("status") == "completed"
        and isinstance(r.get("outputs"), list)
        and bool(r.get("outputs"))
        and all(
            isinstance(o, dict) and bool(o.get("path")) and bool(o.get("sha256"))
            for o in r["outputs"]
        )
        for r in receipts_for_outputs
    )
    from ._source_storage import reference as storage_reference
    import posixpath

    arts = artifacts if artifacts is not None else workspace.artifacts(project_id)
    stale_artifacts = [storage_reference(a) for a in arts if not a.get("current")]
    recs = records if records is not None else workspace.records(project_id)
    claims = [r for r in recs if r.get("kind") == "claim"]
    questions = [r for r in recs if r.get("kind") == "question"]

    present_run_ids = {
        str(r.get("run_id"))
        for r in receipts_for_outputs
        if isinstance(r, dict) and r.get("run_id") and not r.get("_corrupt")
    }
    parsed_claims: list[tuple[dict, set[str], set[str], bool, bool]] = []
    all_claim_run_ids: set[str] = set()
    malformed_claim_errors: list[str] = []
    for rec in claims:
        data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
        malformed_claim = not isinstance(rec.get("data"), dict)
        if malformed_claim:
            malformed_claim_errors.append(f"claim {rec.get('id')!r} has malformed body")
        if "run_ids" not in data:
            claim_run_ids = set()
        else:
            raw_rids = data.get("run_ids")
            if isinstance(raw_rids, list) and all(isinstance(x, str) and x.strip() for x in raw_rids):
                claim_run_ids = {x.strip() for x in raw_rids}
            else:
                claim_run_ids = (
                    {x.strip() for x in raw_rids if isinstance(x, str) and x.strip()}
                    if isinstance(raw_rids, list)
                    else set()
                )
                malformed_claim = True
                malformed_claim_errors.append(f"claim {rec.get('id')!r} has malformed run_ids")

        if "source_ids" not in data:
            claim_source_ids = set()
        else:
            raw_sids = data.get("source_ids")
            if isinstance(raw_sids, list) and all(isinstance(x, str) and x.strip() for x in raw_sids):
                claim_source_ids = {x.strip() for x in raw_sids}
            else:
                claim_source_ids = (
                    {x.strip() for x in raw_sids if isinstance(x, str) and x.strip()}
                    if isinstance(raw_sids, list)
                    else set()
                )
                malformed_claim = True
                malformed_claim_errors.append(f"claim {rec.get('id')!r} has malformed source_ids")

        if "analysis_ids" not in data:
            has_analysis_ids = False
        else:
            raw_aids = data.get("analysis_ids")
            if isinstance(raw_aids, list) and all(isinstance(x, str) and x.strip() for x in raw_aids):
                has_analysis_ids = bool(raw_aids)
            else:
                has_analysis_ids = isinstance(raw_aids, list) and any(
                    isinstance(x, str) and x.strip() for x in raw_aids
                )
                malformed_claim = True
                malformed_claim_errors.append(f"claim {rec.get('id')!r} has malformed analysis_ids")

        all_claim_run_ids.update(claim_run_ids)
        parsed_claims.append((rec, claim_run_ids, claim_source_ids, has_analysis_ids, malformed_claim))

    missing_run_ids_set = all_claim_run_ids - present_run_ids
    run_errors = (
        list(run_verification["errors"])
        + [f"claim references missing run receipt {rid!r}" for rid in sorted(missing_run_ids_set)]
        + malformed_claim_errors
    )

    sources_by_path: dict[str, set[str]] = {}
    for rec in recs:
        if rec.get("kind") != "source":
            continue
        src_data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
        raw_loc = src_data.get("locator")
        if not isinstance(raw_loc, str):
            continue
        loc = raw_loc.strip().replace("\\", "/")
        if not loc or "://" in loc or loc.startswith("/") or re.match(r"^[A-Za-z]:", loc):
            continue
        norm_loc = posixpath.normpath(loc)
        if norm_loc and norm_loc != "." and not norm_loc.startswith(".."):
            sources_by_path.setdefault(norm_loc, set()).add(str(rec["id"]))

    stale_source_ids: set[str] = set()
    has_unscoped_stale_artifact = False
    for a in arts:
        if a.get("current"):
            continue
        if a.get("source_record_id"):
            stale_source_ids.add(str(a["source_record_id"]))
        elif a.get("path") in sources_by_path:
            stale_source_ids.update(sources_by_path[a["path"]])
        elif a.get("role") in {"analysis", "evidence", "figure", "table"}:
            has_unscoped_stale_artifact = True

    has_output_artifacts = any(
        a.get("role") in {"analysis", "figure", "table"} and not a.get("source_record_id")
        for a in arts
    )

    evidence_states = {
        "brief_readiness": readiness_level,
        "output_bytes_verified": (not stale_artifacts) and (not run_errors) and (has_completed_run_outputs or has_output_artifacts),
        "run_imported": trial_summary["total_attempts"] > 0 and run_verification["ok"],
        "stale_upstream_digest": bool(stale_artifacts) or bool(brief_warnings) or bool(run_verification["warnings"]) or bool(run_errors),
    }

    is_brief_approved = readiness_level in {"scaffold_ready", "confirmatory_ready"}
    approved_rq = (
        str(brief_info.get("sharpened_rq") or "").strip() if is_brief_approved else ""
    )
    rq_texts = {
        q["data"]["text"].strip()
        for q in questions
        if isinstance(q, dict)
        and isinstance(q.get("data"), dict)
        and isinstance(q["data"].get("text"), str)
        and q["data"]["text"].strip()
    }
    rq_aligned = bool(approved_rq) and bool(rq_texts) and (approved_rq in rq_texts)

    wf = workflow
    if wf is None:
        wf_path = safe_path(workspace.root, proj_dir / "workflow_state.yml")
        if wf_path.exists():
            from research_hub.workflow_runtime import load_state
            wf = load_state(wf_path)
    next_action = None
    if isinstance(wf, dict) and isinstance(wf.get("pending_action"), dict):
        pa = wf["pending_action"]
        next_action = {
            "action_id": pa.get("action_id"),
            "gate": pa.get("gate"),
            "action_hash": pa.get("action_hash"),
            "status": wf.get("status"),
        }

    warned_run_ids = set(run_verification.get("warned_run_ids") or [])
    affected_claims = []
    for rec, claim_run_ids, claim_source_ids, has_analysis_ids, malformed_claim in parsed_claims:
        if (
            malformed_claim
            or (claim_run_ids & (failed_run_ids | warned_run_ids | missing_run_ids_set))
            or (claim_source_ids & stale_source_ids)
            or (has_unscoped_stale_artifact and has_analysis_ids)
        ):
            affected_claims.append(rec["id"])

    computed_stale = (
        stale_impact
        if stale_impact is not None
        else workspace.compute_stale_impact(
            project_id,
            artifacts=arts,
            records=recs,
            curated_sources=curated_sources,
            run_verification=run_verification,
        )
    )
    affected_claims_set = set(affected_claims) | set(computed_stale.get("stale_claim_ids") or [])
    affected_claims = [c for c in affected_claims] + [
        cid for cid in sorted(affected_claims_set) if cid not in affected_claims
    ]
    if stage_gates is None:
        from .stage_gates import assess_project_gates
        computed_gates = assess_project_gates(
            workspace,
            project_id,
            records=recs,
            artifacts=arts,
            curated_sources=curated_sources,
            run_verification=run_verification,
        )
    else:
        computed_gates = stage_gates

    return {
        "project_id": project_id,
        "archetype": proj.get("archetype"),
        "contribution_type": proj.get("contribution_type"),
        "approved_question": approved_rq,
        "rq_aligned": rq_aligned,
        "readiness_level": readiness_level,
        "trial_summary": trial_summary,
        "evidence_states": evidence_states,
        "stale_artifacts": stale_artifacts,
        "affected_claims": affected_claims,
        "stale_impact": computed_stale,
        "stage_gates": computed_gates,
        "run_warnings": brief_warnings + list(run_verification["warnings"]),
        "run_errors": run_errors,
        "next_consequential_action": next_action,
    }
