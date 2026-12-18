"""Deterministic Stage 4-6 empirical analysis, data, stats, run, and figure verifier."""

from __future__ import annotations

import argparse
import ast
import csv
import glob
import hashlib
import itertools
import json
import math
import os
import posixpath
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from research_hub.context_cli import _is_linked_or_escaped, _load_yaml_checked
from research_hub.run_provenance import _has_any_linked_ancestor, _is_linked_node

TOOL_VERSION = "analysis_verifier.v1"
_NONFINITE_STRINGS = frozenset({"nan", "inf", "-inf", "+inf", "infinity", "-infinity", "+infinity"})
_NULL_STRINGS = frozenset({"", "na", "n/a", "null", "none", "nil"})
_UNIT_INTERVAL_KEYS = frozenset({
    "p", "p_value", "pval", "p_adj", "padj", "q_value", "qval", "fdr",
    "auc", "roc_auc", "pr_auc", "accuracy", "acc", "precision", "recall",
    "f1", "f1_score", "sensitivity", "specificity", "prob", "probability",
    "proportion", "auc_roc", "auroc", "auprc",
})
_UPPER_ONE_KEYS = frozenset({"r2", "r_squared"})
_NONNEG_KEYS = frozenset({
    "sd", "std", "stdev", "se", "sem", "rmse", "mae", "mse", "variance", "var",
    "n", "sample_size", "n_total", "n_samples", "count",
})
_COUNT_KEYS = frozenset({"n", "sample_size", "n_total", "n_samples"})
_ID_CANDIDATES = ("id", "sample_id", "subject_id", "patient_id", "entity_id", "record_id", "row_id", "uid")
_SPLIT_CANDIDATES = ("split", "partition", "subset", "dataset_split")
_COMPLETE_STATUSES = frozenset({"complete", "completed", "done", "verified"})
_REMOTE_URL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_SPLIT_STEM_RE = re.compile(
    r"^(.*?)(?:^|[._-])(train|val|valid|validation|dev|test|holdout)(?:$|[._-])(.*)$"
)
_EMBEDDED_FIGURE_SENTINELS = frozenset({
    "embedded-in-manuscript",
    "embedded-in-supporting-information",
    "embedded-in-presentation",
})
_KEY_VAL_PAIR_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9_]{0,31})\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)(?![A-Za-z0-9_.])"
)
_STAT_HINT_KEYS = (
    _UNIT_INTERVAL_KEYS
    | _UPPER_ONE_KEYS
    | _NONNEG_KEYS
    | {"metrics", "results", "ci_low", "ci_lower", "ci_high", "ci_upper", "estimate", "mean", "effect_size", "cohens_d"}
)
_PROTECTED_RESEARCH_METADATA = frozenset({
    "data_dictionary.yml",
    "experiment_matrix.yml",
    "project_manifest.yml",
    "design_brief.md",
    "topic_dossier.md",
    "topic_dossier.docx",
    "topic_dossier.bib",
    "topic_dossier.gaps.yml",
    "literature_matrix.md",
    "decisions.md",
    "open_questions.md",
    "run_log.md",
    "workflow_state.yml",
    "workspace.sqlite3",
    "project.json",
})
_COMMAND_INTERPRETERS = frozenset({"python", "python3", "py", "bash", "sh", "uv", "rscript"})
_POSIX_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "fish"})
_CMD_SHELLS = frozenset({"cmd", "cmd.exe"})
_PS_SHELLS = frozenset({"powershell", "powershell.exe", "pwsh", "pwsh.exe"})
_PYTHON_BINS = frozenset({"python", "python3", "py", "python.exe", "python3.exe", "py.exe"})
_RSCRIPT_BINS = frozenset({"rscript", "rscript.exe"})
_TRANSPARENT_WRAPPERS = frozenset({
    "env", "timeout", "srun", "torchrun", "accelerate", "mpirun", "mpiexec",
    "nohup", "nice", "stdbuf", "uv", "conda", "poetry", "pdm", "pixi",
})
_SHELL_DELIMS = frozenset({"|", "&", ";", "(", ")", "<", ">"})
_CMD_RESET_DELIMS = frozenset({"|", "&", ";", "(", ")"})
_WIN_LEGAL_SHELL_CHARS = frozenset({"&", ";", "(", ")"})
_LONG_SUBCMD_FLAGS = frozenset({"--command", "--cmd"})
_POSIX_SHELL_C_FLAG_RE = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
_PYTHON_C_OPT_RE = re.compile(r"^-[uBdEiIOPqRsStvx]*c(.*)$")
_POSIX_ATTACHED_C_FLAG_RE = re.compile(r"^-[A-Za-z]*c(.+)$")
_POSIX_ATTACHED_C_SQ_RE = re.compile(r"^-[A-Za-z]*c('.*)$")
_ASSIGN_LHS_RE = re.compile(r"^(?:--?[A-Za-z0-9][A-Za-z0-9_.-]*|\+[A-Za-z0-9_.-]+|[A-Z_][A-Z0-9_]*)$")
_ENV_VAR_LHS_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_WIN_SLASH_FLAG_RE = re.compile(r"^/[A-Za-z][A-Za-z0-9_.-]*:(.+)$")
_WHOLE_FLAG_ASSIGN_RE = re.compile(r"^(?:--?[A-Za-z0-9][A-Za-z0-9_.-]*|\+[A-Za-z0-9_.-]+)=(.+)$")
_SHORT_ATTACHED_FLAG_RE = re.compile(r"^-[A-Za-z](.+)$")
_SHORT_FLAG_PREFIX_RE = re.compile(r"^(?:-[A-Za-z]|-[A-Za-z]+[ce])$")
_SHORT_FLAGS_ONLY_RE = re.compile(r"^-[A-Za-z]+$")
_QUOTED_STRING_RE = re.compile(r"""(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')""")
_IO_MODE_STRINGS = frozenset({
    "r", "rb", "rt", "r+", "rb+", "r+b",
    "w", "wb", "wt", "w+", "wb+", "w+b",
    "a", "ab", "at", "a+", "ab+", "a+b",
    "x", "xb", "xt", "x+", "xb+", "x+b",
    "u", "ru", "utf-8", "utf8", "utf-16", "latin-1", "latin1", "ascii", "cp1252",
    "ignore", "strict", "replace",
})
_SCRIPT_LAUNCH_SUFFIXES = frozenset({".py", ".sh", ".ps1", ".r", ".bat", ".cmd", ".exe", ".jl"})
_PROTECTED_CMD_SUFFIXES = frozenset({
    ".py", ".sh", ".ps1", ".r", ".jl", ".ipynb", ".mjs", ".js", ".ts",
    ".sql", ".json", ".csv", ".tsv", ".jsonl", ".yml", ".yaml",
    ".parquet", ".bin", ".pt", ".pth", ".ckpt", ".onnx", ".tex",
    ".txt", ".log", ".out", ".dat", ".pkl", ".pickle", ".npy", ".npz",
    ".h5", ".hdf5", ".feather", ".arrow", ".rds", ".rda", ".sav", ".dta",
    ".mat", ".nc", ".db", ".sqlite", ".png", ".pdf", ".svg", ".jpg",
    ".jpeg", ".webp", ".tif", ".tiff", ".toml", ".ini", ".cfg", ".conf",
})


def _strip_matching_quotes(s: str) -> str:
    """Strip one balanced pair of outer single or double quotes if present."""
    t = s.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in {'"', "'"}:
        return t[1:-1].strip()
    return t


def _classify_executable_token(tok: str) -> str | None:
    """Classify an executable token into interpreter/shell/wrapper role without matching relative script dirs."""
    t = tok.strip().strip("\"'")
    if not t:
        return None
    norm = t.replace("\\", "/")
    path_obj = Path(norm)
    suf = path_obj.suffix.lower()
    if suf in (_SCRIPT_LAUNCH_SUFFIXES - {".exe"}):
        return None
    if "/" in norm and not (
        norm.startswith(("/", "./", "../"))
        or re.match(r"^[A-Za-z]:/", norm)
        or norm.lower().endswith(".exe")
        or any(seg.lower() in {"bin", "scripts", ".venv", "venv", "conda"} for seg in path_obj.parts[:-1])
    ):
        return None
    base = path_obj.name.lower()
    stem = path_obj.stem.lower()
    if base in _POSIX_SHELLS or stem in _POSIX_SHELLS:
        return "posix_shell"
    if base in _CMD_SHELLS or stem == "cmd":
        return "cmd_shell"
    if base in _PS_SHELLS or stem in {"powershell", "pwsh"}:
        return "ps_shell"
    if base in _PYTHON_BINS or stem in {"python", "python3", "py"}:
        return "python"
    if base in _RSCRIPT_BINS or stem == "rscript":
        return "rscript"
    if base in _TRANSPARENT_WRAPPERS or stem in _TRANSPARENT_WRAPPERS:
        return "wrapper"
    return None


def _is_interpreter_token(tok: str) -> bool:
    """Return True when a token names an interpreter/wrapper without matching relative path dirs."""
    return _classify_executable_token(tok) is not None


def _tail_is_single_subcmd_arg(tail_tokens: list[tuple[str, bool]] | None) -> bool:
    """Return True when a shell tail is a single quoted/structured command string rather than an unquoted multi-token tail."""
    if not tail_tokens or len(tail_tokens) != 1:
        return False
    tok, is_quoted_or_struct = tail_tokens[0]
    return bool(is_quoted_or_struct and tok.strip() and _classify_executable_token(tok) is None)


class _SubcmdTracker:
    """Track command position to distinguish shell/interpreter -c from user-script flags."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.mode = "init"
        self.wrapper_bin = ""
        self.expect_subcmd = False
        self.subcmd_kind: str = ""
        self.consume_next = ""

    def allows_subcmd_flags(self) -> bool:
        return self.mode != "user_args"

    def handle_double_dash(self) -> bool:
        """Handle `--`: end wrapper flags (resetting to `init`) or switch active command to `user_args`."""
        if self.mode == "wrapper" and not self.expect_subcmd and not self.consume_next:
            self.reset()
            return False
        self.mode = "user_args"
        self.expect_subcmd = False
        self.subcmd_kind = ""
        self.consume_next = ""
        return True

    def step(self, tok: str) -> bool:
        """Advance state for `tok` and return True iff `tok` itself is a subcommand payload."""
        return self.step_ex(tok)[0]

    def step_ex(
        self,
        tok: str,
        *,
        tail_tokens: list[tuple[str, bool]] | None = None,
    ) -> tuple[bool, str, str | None]:
        """Advance state for `tok` and return `(is_subcmd_arg, subcmd_kind, attached_payload)`."""
        t = tok.strip()
        low = t.lower()
        if self.expect_subcmd:
            kind = self.subcmd_kind or "shell"
            self.expect_subcmd = False
            self.subcmd_kind = ""
            if kind != "rscript":
                self.mode = "user_args"
            return (True, kind, None)
        if self.consume_next:
            kind = self.consume_next
            self.consume_next = ""
            if kind == "end_pre_script":
                self.mode = "user_args"
            return (False, "", None)

        if self.mode == "init":
            if t == "&":
                return (False, "", None)
            if "=" in t and _ENV_VAR_LHS_RE.match(t.split("=", 1)[0]):
                return (False, "", None)
            cls = _classify_executable_token(t)
            if cls == "wrapper":
                self.mode = "wrapper"
                self.wrapper_bin = Path(t.strip().strip("\"'").replace("\\", "/")).stem.lower()
                return (False, "", None)
            if cls is not None:
                self.mode = cls
                return (False, "", None)
            if t.startswith("-"):
                if low in _LONG_SUBCMD_FLAGS:
                    self.expect_subcmd = True
                    self.subcmd_kind = "shell"
                    return (False, "", None)
                if "=" in t:
                    lhs, rhs = t.split("=", 1)
                    if lhs.lower() in _LONG_SUBCMD_FLAGS:
                        self.mode = "user_args"
                        return (False, "shell", rhs.strip() or None)
                return (False, "", None)
            self.mode = "user_args"
            return (False, "", None)

        if self.mode == "wrapper":
            if "=" in t and _ENV_VAR_LHS_RE.match(t.split("=", 1)[0]):
                return (False, "", None)
            if t in {"run", "exec"}:
                return (False, "", None)
            if t.startswith("-"):
                wrapper_arg_flags = {
                    "--project", "--directory", "-c", "--unset", "-p", "-n",
                    "--with", "-w", "--from", "--python", "-k", "--kill-after", "-s", "--signal",
                }
                if self.wrapper_bin == "env":
                    wrapper_arg_flags.add("-u")
                if low in wrapper_arg_flags:
                    self.consume_next = "stay"
                elif low in _LONG_SUBCMD_FLAGS:
                    self.expect_subcmd = True
                    self.subcmd_kind = "shell"
                elif "=" in t:
                    lhs, rhs = t.split("=", 1)
                    if lhs.lower() in _LONG_SUBCMD_FLAGS:
                        self.mode = "user_args"
                        return (False, "shell", rhs.strip() or None)
                return (False, "", None)
            cls = _classify_executable_token(t)
            if cls == "wrapper":
                self.wrapper_bin = Path(t.strip().strip("\"'").replace("\\", "/")).stem.lower()
                return (False, "", None)
            if cls is not None:
                self.mode = cls
                return (False, "", None)
            norm = t.strip("\"'").replace("\\", "/")
            if Path(norm).suffix.lower() in _SCRIPT_LAUNCH_SUFFIXES or "/" in norm:
                self.mode = "user_args"
            return (False, "", None)

        if self.mode == "posix_shell":
            if bool(_POSIX_SHELL_C_FLAG_RE.match(t)) or low in _LONG_SUBCMD_FLAGS:
                self.expect_subcmd = True
                self.subcmd_kind = "shell"
                return (False, "", None)
            m_sh_att = _POSIX_ATTACHED_C_FLAG_RE.match(t)
            if m_sh_att and not m_sh_att.group(1).isalpha():
                self.mode = "user_args"
                return (False, "shell", m_sh_att.group(1).strip() or None)
            if "=" in t:
                lhs, rhs = t.split("=", 1)
                if lhs.lower() in _LONG_SUBCMD_FLAGS:
                    self.mode = "user_args"
                    return (False, "shell", rhs.strip() or None)
            if t in {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}:
                self.consume_next = "stay"
                return (False, "", None)
            if t.startswith("-") or t.startswith("+"):
                return (False, "", None)
            self.mode = "user_args"
            return (False, "", None)

        if self.mode == "cmd_shell":
            if low in {"/c", "/k"}:
                if _tail_is_single_subcmd_arg(tail_tokens):
                    self.expect_subcmd = True
                    self.subcmd_kind = "shell"
                else:
                    self.reset()
                return (False, "", None)
            if t.startswith("/"):
                return (False, "", None)
            self.mode = "user_args"
            return (False, "", None)

        if self.mode == "ps_shell":
            if low in {"-c", "-command", "--command"}:
                if _tail_is_single_subcmd_arg(tail_tokens):
                    self.expect_subcmd = True
                    self.subcmd_kind = "shell"
                else:
                    self.reset()
                return (False, "", None)
            if "=" in t:
                lhs, rhs = t.split("=", 1)
                if lhs.lower() in {"-c", "-command", "--command"}:
                    self.mode = "user_args"
                    return (False, "shell", rhs.strip() or None)
            if low in {"-f", "-file"}:
                self.consume_next = "end_pre_script"
                return (False, "", None)
            if low in {"-executionpolicy", "-ep", "-windowstyle", "-inputformat", "-outputformat"}:
                self.consume_next = "stay"
                return (False, "", None)
            if t.startswith("-"):
                return (False, "", None)
            self.mode = "user_args"
            return (False, "", None)

        if self.mode == "python":
            m_py_c = _PYTHON_C_OPT_RE.match(t)
            if m_py_c:
                attached = m_py_c.group(1)
                if attached:
                    self.mode = "user_args"
                    return (False, "python", attached)
                self.expect_subcmd = True
                self.subcmd_kind = "python"
                return (False, "", None)
            if t == "-m":
                self.consume_next = "end_pre_script"
                return (False, "", None)
            if t.startswith("-m") and len(t) > 2:
                self.mode = "user_args"
                return (False, "", None)
            if t in {"-W", "-X", "--check-hash-based-pycs"}:
                self.consume_next = "stay"
                return (False, "", None)
            if t.startswith("-"):
                return (False, "", None)
            self.mode = "user_args"
            return (False, "", None)

        if self.mode == "rscript":
            if t in {"-e", "--expr"}:
                self.expect_subcmd = True
                self.subcmd_kind = "rscript"
                return (False, "", None)
            if t.startswith("--expr="):
                attached = t.split("=", 1)[1].strip()
                return (False, "rscript", attached or None)
            if t.startswith("-e") and len(t) > 2:
                attached = t[2:].strip()
                return (False, "rscript", attached or None)
            if t == "--args":
                self.mode = "user_args"
                return (False, "", None)
            if t.startswith("-"):
                return (False, "", None)
            self.mode = "user_args"
            return (False, "", None)

        # user_args: script flags belong to the user script, not shell subcommands
        return (False, "", None)


def _tokenize_windows_argv(raw: str) -> list[tuple[str, bool]]:
    """Tokenize Windows CommandLineToArgvW/subprocess.list2cmdline strings keeping literal metachars."""
    text = raw.strip()
    n = len(text)
    i = 0
    tokens: list[tuple[str, bool]] = []
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        buf: list[str] = []
        in_double = False
        had_quotes = False
        while i < n:
            ch = text[i]
            if not in_double and ch.isspace():
                break
            if ch == "\\":
                k = 0
                while i + k < n and text[i + k] == "\\":
                    k += 1
                if i + k < n and text[i + k] == '"':
                    buf.append("\\" * (k // 2))
                    if k % 2 == 1:
                        buf.append('"')
                    else:
                        in_double = not in_double
                        had_quotes = True
                    i += k + 1
                else:
                    buf.append("\\" * k)
                    i += k
            elif ch == '"':
                in_double = not in_double
                had_quotes = True
                i += 1
            else:
                buf.append(ch)
                i += 1
        tok = "".join(buf)
        if tok or had_quotes:
            tokens.append((tok, had_quotes))
    return tokens


def _tokenize_posix_shell(raw: str) -> list[tuple[str, bool, bool]]:
    """Tokenize POSIX shell strings with balanced quotes, backslash-escaped spaces, and command-reset markers."""
    text = raw.strip()
    n = len(text)
    i = 0
    tokens: list[tuple[str, bool, bool]] = []
    cmd_reset = True
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        if text[i] in _SHELL_DELIMS:
            delim = text[i]
            if delim in _CMD_RESET_DELIMS:
                cmd_reset = True
            i += 1
            if i < n and text[i] == delim and delim in {"|", "&", ">", "<"}:
                i += 1
            continue
        buf: list[str] = []
        in_single = False
        in_double = False
        had_quotes = False
        while i < n:
            ch = text[i]
            if in_single:
                if ch == "'":
                    in_single = False
                else:
                    buf.append(ch)
                i += 1
            elif in_double:
                if ch == "\\":
                    k = 0
                    while i + k < n and text[i + k] == "\\":
                        k += 1
                    if i + k < n and text[i + k] == '"':
                        buf.append("\\" * (k // 2))
                        if k % 2 == 1:
                            buf.append('"')
                            i += k + 1
                        else:
                            in_double = False
                            i += k + 1
                    else:
                        buf.append("\\" * k)
                        i += k
                elif ch == '"':
                    in_double = False
                    i += 1
                else:
                    buf.append(ch)
                    i += 1
            else:
                if ch.isspace() or ch in _SHELL_DELIMS:
                    break
                if ch == '"':
                    in_double = True
                    had_quotes = True
                    i += 1
                elif (
                    ch == "'"
                    and "'" in text[i + 1 :]
                    and (
                        not buf
                        or buf[-1] in {"=", ":", "/", "\\"}
                        or bool(_SHORT_FLAG_PREFIX_RE.match("".join(buf)))
                    )
                ):
                    in_single = True
                    had_quotes = True
                    i += 1
                elif ch == "\\" and i + 1 < n and text[i + 1].isspace():
                    buf.append(text[i + 1])
                    i += 2
                elif ch == "\\" and i + 1 < n and text[i + 1] == '"':
                    buf.append('"')
                    i += 2
                else:
                    buf.append(ch)
                    i += 1
        tok = "".join(buf)
        if tok or had_quotes:
            tokens.append((tok, had_quotes, cmd_reset))
            cmd_reset = False
    return tokens


def _looks_like_subcommand(val: str, root: Path | None = None) -> bool:
    """Return True when a spaced string represents a nested shell command rather than a file path."""
    if not any(ch.isspace() for ch in val):
        return False
    if root is not None:
        try:
            if (root / val.strip().replace("\\", "/")).exists():
                return False
        except OSError:
            pass
    first = val.strip().split(None, 1)[0]
    if _is_interpreter_token(first):
        return True
    if any(op in val for op in ("&&", "||", " | ", ">", "<", '"')):
        return True
    if ";" in val:
        for seg in val.split(";")[1:]:
            seg_s = seg.strip()
            if seg_s and _is_interpreter_token(seg_s.split(None, 1)[0]):
                return True
    return False


def _looks_like_shell_command_line(s: str, root: Path | None = None) -> bool:
    """Return True when a string looks like a full command line rather than a single structured argv element."""
    st = s.strip()
    if not any(ch.isspace() for ch in st):
        return False
    if root is not None:
        try:
            if (root / st.replace("\\", "/")).exists():
                return False
        except OSError:
            pass
    if _looks_like_subcommand(st, root=root):
        return True
    first = st.split(None, 1)[0].strip("\"'").replace("\\", "/")
    return Path(first).suffix.lower() in _SCRIPT_LAUNCH_SUFFIXES


def _token_resolves_existing(tok: str, root: Path | None) -> bool:
    """Return True when `tok` (or its flag value) resolves to an existing path under `root`."""
    if root is None:
        return False
    cand = tok.strip()
    if "=" in cand:
        lhs, rhs = cand.split("=", 1)
        if _ASSIGN_LHS_RE.match(lhs):
            cand = _strip_matching_quotes(rhs.strip())
    elif _WIN_SLASH_FLAG_RE.match(cand):
        m_win = _WIN_SLASH_FLAG_RE.match(cand)
        cand = _strip_matching_quotes(m_win.group(1).strip()) if m_win else ""
    if not cand:
        return False
    try:
        return (root / cand.replace("\\", "/")).exists()
    except OSError:
        return False


def _merge_candidate_tuples(cands: list[tuple[str, bool, bool]]) -> list[tuple[str, bool, bool]]:
    """Deduplicate `(cand, existing_only, explicit_path)` tuples, preferring non-existing_only and explicit_path."""
    merged: dict[str, tuple[bool, bool]] = {}
    for cand, existing_only, explicit_path in cands:
        cleaned = cand.strip()
        if not cleaned:
            continue
        if cleaned not in merged:
            merged[cleaned] = (existing_only, explicit_path)
        else:
            prev_eo, prev_ep = merged[cleaned]
            merged[cleaned] = (prev_eo and existing_only, prev_ep or explicit_path)
    return [(cand, eo, ep) for cand, (eo, ep) in merged.items()]


_SUBPROCESS_CALL_NAMES = frozenset({
    "subprocess.run", "subprocess.Popen", "subprocess.call",
    "subprocess.check_call", "subprocess.check_output",
    "subprocess.getoutput", "subprocess.getstatusoutput",
    "os.system", "os.popen",
})
_DIR_ARG0_CALL_NAMES = frozenset({
    "os.makedirs", "os.mkdir", "os.rmdir", "os.removedirs",
    "os.listdir", "os.scandir", "os.walk", "os.chdir",
    "shutil.rmtree", "makedirs", "mkdir", "rmtree", "listdir", "scandir", "walk",
})
_DIR_TWO_ARG_CALL_NAMES = frozenset({"shutil.copytree", "copytree"})
_PATH_CTOR_NAMES = frozenset({
    "Path", "pathlib.Path", "PurePath", "pathlib.PurePath",
    "PurePosixPath", "pathlib.PurePosixPath", "PureWindowsPath", "pathlib.PureWindowsPath",
    "PosixPath", "pathlib.PosixPath", "WindowsPath", "pathlib.WindowsPath",
})
_PATH_JOIN_NAMES = frozenset({"os.path.join", "posixpath.join", "ntpath.join"})
_ARG0_IO_CALL_NAMES = frozenset({
    "open", "io.open", "codecs.open", "gzip.open", "bz2.open", "lzma.open",
    "sqlite3.connect", "h5py.File", "glob.glob", "glob.iglob",
    "os.remove", "os.unlink", "torch.load", "joblib.load", "pickle.load",
    "np.load", "numpy.load", "np.loadtxt", "numpy.loadtxt",
    "np.save", "numpy.save", "np.savez", "numpy.savez",
    "np.savez_compressed", "numpy.savez_compressed", "np.savetxt", "numpy.savetxt",
    "plt.savefig", "pyplot.savefig", "matplotlib.pyplot.savefig", "plt.imsave", "cv2.imwrite",
    "pd.read_csv", "pandas.read_csv", "pd.read_json", "pandas.read_json",
    "pd.read_parquet", "pandas.read_parquet", "pd.read_excel", "pandas.read_excel",
    "pd.read_pickle", "pandas.read_pickle", "pd.read_feather", "pandas.read_feather",
    "pd.read_hdf", "pandas.read_hdf", "json.load", "yaml.safe_load", "yaml.load",
    "toml.load", "tomllib.load",
})
_ARG1_IO_CALL_NAMES = frozenset({
    "torch.save", "pickle.dump", "cPickle.dump", "joblib.dump",
    "json.dump", "yaml.safe_dump", "yaml.dump", "toml.dump",
})
_BOTH_ARG_FILE_CALL_NAMES = frozenset({
    "shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.move",
    "os.rename", "os.replace",
})
_METHOD_ARG0_IO_ATTRS = frozenset({
    "to_csv", "to_json", "to_parquet", "to_excel", "to_pickle",
    "to_feather", "to_hdf", "savefig", "imsave", "imwrite", "save", "write_to_file",
})
_DISPLAY_CALL_NAMES = frozenset({
    "print", "logging.debug", "logging.info", "logging.warning", "logging.error", "logging.critical",
    "warnings.warn",
})
_PATH_RECEIVER_ATTRS = frozenset({
    "write_text", "write_bytes", "read_text", "read_bytes", "open", "touch", "unlink",
})
_PATH_RECEIVER_TARGET_ATTRS = frozenset({"rename", "replace", "symlink_to", "hardlink_to"})
_PATH_KWARG_NAMES = frozenset({
    "file", "path", "fname", "filepath", "filepath_or_buffer", "path_or_buf",
    "f", "filename", "fp", "stream", "src", "dst", "target", "database", "pathname", "top",
})


def _ast_call_name(node: ast.AST, aliases: dict[str, str] | None = None) -> str:
    """Return dotted attribute/name string for an AST call target (e.g. 'os.path.join'), resolving import aliases."""
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id) if aliases else node.id
    if isinstance(node, ast.Attribute):
        base = _ast_call_name(node.value, aliases)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _join_path_parts(parts: list[str]) -> str | None:
    cleaned = [p for p in parts if p]
    if not cleaned:
        return None
    acc = cleaned[0]
    for seg in cleaned[1:]:
        if seg.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[/\\]", seg):
            acc = seg
        else:
            acc = acc.rstrip("/\\") + "/" + seg
    return acc


_MAX_AST_LOOP_UNROLL = 16
_MAX_FORMAT_WIDTH = 128
_MAX_FORMATTED_LEN = 512


def _eval_numeric_binop(
    op: ast.operator, left: int | float, right: int | float
) -> int | float | None:
    """Safely evaluate bounded numeric binary operations without raising overflow/zero-div errors."""
    if isinstance(left, bool) or isinstance(right, bool):
        return None
    try:
        res_n: int | float | None = None
        if isinstance(op, ast.Add):
            res_n = left + right
        elif isinstance(op, ast.Sub):
            res_n = left - right
        elif isinstance(op, ast.Mult):
            res_n = left * right
        elif isinstance(op, ast.Div) and right != 0:
            res_n = left / right
        elif isinstance(op, ast.FloorDiv) and right != 0:
            res_n = left // right
        elif isinstance(op, ast.Mod) and right != 0:
            res_n = left % right
    except (ValueError, TypeError, OverflowError, ZeroDivisionError):
        return None
    if res_n is None:
        return None
    if isinstance(res_n, float) and not math.isfinite(res_n):
        return None
    if isinstance(res_n, int) and res_n.bit_length() > 1024:
        return None
    return res_n


def _resolve_ast_scalar(
    node: ast.AST,
    env: dict[str, str],
    *,
    aliases: dict[str, str] | None = None,
    scalars: dict[str, Any] | None = None,
    depth: int = 0,
) -> str | int | float | bool | None:
    """Statically resolve safe scalar AST expressions (str, int, float, bool, simple arithmetic/casts)."""
    if depth > 16:
        return None
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (str, int, float, bool)):
            if isinstance(node.value, float) and not math.isfinite(node.value):
                return None
            if isinstance(node.value, int) and not isinstance(node.value, bool) and node.value.bit_length() > 1024:
                return None
            return node.value
        return None
    if isinstance(node, ast.Name):
        if scalars is not None and node.id in scalars:
            return scalars[node.id]
        return env.get(node.id)
    if isinstance(node, ast.UnaryOp):
        operand = _resolve_ast_scalar(node.operand, env, aliases=aliases, scalars=scalars, depth=depth + 1)
        if isinstance(operand, (int, float)) and not isinstance(operand, bool):
            try:
                if isinstance(node.op, ast.USub):
                    return -operand
                if isinstance(node.op, ast.UAdd):
                    return +operand
            except (TypeError, OverflowError):
                return None
        return None
    if isinstance(node, ast.JoinedStr):
        return _resolve_ast_path_expr(node, env, aliases=aliases, scalars=scalars, depth=depth + 1)
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Div):
            left = _resolve_ast_scalar(node.left, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            right = _resolve_ast_scalar(node.right, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            if (
                isinstance(left, (int, float))
                and not isinstance(left, bool)
                and isinstance(right, (int, float))
                and not isinstance(right, bool)
            ):
                return _eval_numeric_binop(node.op, left, right)
            return _resolve_ast_path_expr(node, env, aliases=aliases, scalars=scalars, depth=depth + 1)
        if isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod)):
            left = _resolve_ast_scalar(node.left, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            right = _resolve_ast_scalar(node.right, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            if isinstance(node.op, ast.Add) and isinstance(left, str) and isinstance(right, str):
                res_s = left + right
                return res_s if len(res_s) <= _MAX_FORMATTED_LEN else None
            if (
                isinstance(node.op, ast.Mult)
                and isinstance(left, str)
                and isinstance(right, int)
                and not isinstance(right, bool)
                and 0 <= right <= 64
            ):
                res_s = left * right
                return res_s if len(res_s) <= _MAX_FORMATTED_LEN else None
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                return _eval_numeric_binop(node.op, left, right)
        return None
    if isinstance(node, ast.Call):
        call_name = _ast_call_name(node.func, aliases)
        if call_name in _PATH_CTOR_NAMES or call_name in _PATH_JOIN_NAMES:
            return _resolve_ast_path_expr(node, env, aliases=aliases, scalars=scalars, depth=depth + 1)
        if isinstance(node.func, ast.Name) and len(node.args) == 1 and not node.keywords:
            arg_val = _resolve_ast_scalar(node.args[0], env, aliases=aliases, scalars=scalars, depth=depth + 1)
            if arg_val is not None:
                if node.func.id == "str":
                    try:
                        s_val = str(arg_val)
                    except (ValueError, TypeError, OverflowError):
                        return None
                    return s_val if len(s_val) <= _MAX_FORMATTED_LEN else None
                if node.func.id == "int" and isinstance(arg_val, (int, float, str)) and not isinstance(arg_val, bool):
                    try:
                        iv = int(arg_val)
                        return iv if iv.bit_length() <= 1024 else None
                    except (ValueError, TypeError, OverflowError):
                        return None
                if node.func.id == "float" and isinstance(arg_val, (int, float, str)) and not isinstance(arg_val, bool):
                    try:
                        fv = float(arg_val)
                        return fv if math.isfinite(fv) else None
                    except (ValueError, TypeError, OverflowError):
                        return None
    return None


def _resolve_formatted_value(
    part: ast.FormattedValue,
    env: dict[str, str],
    *,
    aliases: dict[str, str] | None = None,
    scalars: dict[str, Any] | None = None,
    depth: int = 0,
) -> str | None:
    """Resolve an `ast.FormattedValue` honoring `conversion` and `format_spec` safely."""
    val = _resolve_ast_scalar(part.value, env, aliases=aliases, scalars=scalars, depth=depth + 1)
    if val is None:
        return None
    spec_str = ""
    if part.format_spec is not None:
        if isinstance(val, str) and "*" in val:
            return None
        spec_resolved = _resolve_ast_path_expr(
            part.format_spec, env, aliases=aliases, scalars=scalars, depth=depth + 1
        )
        if spec_resolved is None:
            return None
        spec_str = spec_resolved
        for m in re.findall(r"\d+", spec_str):
            stripped = m.lstrip("0") or "0"
            if len(stripped) > 10:
                return None
            try:
                if int(stripped) > _MAX_FORMAT_WIDTH:
                    return None
            except ValueError:
                return None
    if part.conversion == 115:
        val = str(val)
    elif part.conversion == 114:
        val = repr(val)
    elif part.conversion == 97:
        val = ascii(val)
    try:
        formatted = format(val, spec_str) if spec_str else str(val)
    except (ValueError, TypeError, OverflowError):
        return None
    if len(formatted) > _MAX_FORMATTED_LEN or "\n" in formatted or "\r" in formatted:
        return None
    return formatted


def _resolve_static_for_iter(
    iter_node: ast.AST,
    env: dict[str, str],
    *,
    aliases: dict[str, str] | None = None,
    scalars: dict[str, Any] | None = None,
) -> list[Any] | None:
    """Return bounded unrolled items for small static `range(...)` or tuple/list literals."""
    if isinstance(iter_node, (ast.Tuple, ast.List)):
        if len(iter_node.elts) > _MAX_AST_LOOP_UNROLL:
            return None
        items: list[Any] = []
        for elt in iter_node.elts:
            val = _resolve_ast_scalar(elt, env, aliases=aliases, scalars=scalars)
            if val is None:
                return None
            items.append(val)
        return items
    if isinstance(iter_node, ast.Call):
        if _ast_call_name(iter_node.func, aliases) == "range" and not iter_node.keywords:
            if not (1 <= len(iter_node.args) <= 3):
                return None
            r_args: list[int] = []
            for arg in iter_node.args:
                val = _resolve_ast_scalar(arg, env, aliases=aliases, scalars=scalars)
                if not isinstance(val, int) or isinstance(val, bool):
                    return None
                r_args.append(val)
            try:
                r = range(*r_args)
                if len(r) > _MAX_AST_LOOP_UNROLL:
                    return None
                return list(r)
            except (ValueError, TypeError, OverflowError):
                return None
    return None


def _collect_mutated_names(node: ast.AST) -> set[str]:
    """Collect variable names assigned, bound, or deleted within an AST subtree."""
    names: set[str] = set()

    def _add_target(tgt: ast.AST | None) -> None:
        if tgt is None:
            return
        if isinstance(tgt, ast.Name):
            names.add(tgt.id)
        elif isinstance(tgt, (ast.Tuple, ast.List)):
            for elt in tgt.elts:
                _add_target(elt)

    for sub in ast.walk(node):
        if isinstance(sub, ast.Assign):
            for t in sub.targets:
                _add_target(t)
        elif isinstance(sub, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            _add_target(sub.target)
        elif isinstance(sub, ast.Delete):
            for t in sub.targets:
                _add_target(t)
        elif isinstance(sub, (ast.For, ast.AsyncFor)):
            _add_target(sub.target)
        elif isinstance(sub, (ast.With, ast.AsyncWith)):
            for item in sub.items:
                _add_target(item.optional_vars)
        elif isinstance(sub, ast.ExceptHandler) and isinstance(sub.name, str):
            names.add(sub.name)
    return names


def _is_ast_path_obj(
    node: ast.AST,
    aliases: dict[str, str] | None = None,
    path_vars: set[str] | None = None,
) -> bool:
    """Return True when an AST expression statically represents a `pathlib.Path` object (not a `str`)."""
    if isinstance(node, ast.Name):
        return path_vars is not None and node.id in path_vars
    if isinstance(node, ast.Call):
        return _ast_call_name(node.func, aliases) in _PATH_CTOR_NAMES
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _is_ast_path_obj(node.left, aliases, path_vars) or _is_ast_path_obj(node.right, aliases, path_vars)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return any(_is_ast_path_obj(elt, aliases, path_vars) for elt in node.elts)
    return False


def _is_ast_platform_path_str(
    node: ast.AST,
    *,
    aliases: dict[str, str] | None = None,
    path_vars: set[str] | None = None,
    path_str_vars: set[str] | None = None,
) -> bool:
    """Return True when an AST string expression may vary across platforms (e.g. `str(Path)`, `os.path.join`)."""
    if isinstance(node, ast.Name):
        return (path_str_vars is not None and node.id in path_str_vars) or (
            path_vars is not None and node.id in path_vars
        )
    if isinstance(node, ast.Call):
        cname = _ast_call_name(node.func, aliases)
        if cname in _PATH_JOIN_NAMES or cname in _PATH_CTOR_NAMES or cname in {"os.fspath", "fspath"}:
            return True
        if isinstance(node.func, ast.Name) and node.func.id in {"str", "repr", "ascii"} and node.args:
            return _is_ast_path_obj(node.args[0], aliases, path_vars) or _is_ast_platform_path_str(
                node.args[0], aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
            )
        if isinstance(node.func, ast.Attribute):
            if _is_ast_path_obj(node.func.value, aliases, path_vars) or _is_ast_platform_path_str(
                node.func.value, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
            ):
                return True
        return False
    if isinstance(node, ast.Subscript):
        return _is_ast_platform_path_str(
            node.value, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
        )
    if isinstance(node, ast.JoinedStr):
        for part in node.values:
            if isinstance(part, ast.FormattedValue) and (
                _is_ast_path_obj(part.value, aliases, path_vars)
                or _is_ast_platform_path_str(
                    part.value, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
                )
            ):
                return True
        return False
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Div):
            return (
                _is_ast_path_obj(node.left, aliases, path_vars)
                or _is_ast_path_obj(node.right, aliases, path_vars)
                or _is_ast_platform_path_str(
                    node.left, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
                )
                or _is_ast_platform_path_str(
                    node.right, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
                )
            )
        if isinstance(node.op, (ast.Add, ast.Mult)):
            return _is_ast_platform_path_str(
                node.left, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
            ) or _is_ast_platform_path_str(
                node.right, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
            )
        return False
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return any(
            _is_ast_platform_path_str(elt, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars)
            for elt in node.elts
        )
    return False


def _resolve_ast_bool(
    node: ast.AST,
    env: dict[str, str],
    *,
    aliases: dict[str, str] | None = None,
    scalars: dict[str, Any] | None = None,
    path_vars: set[str] | None = None,
    path_str_vars: set[str] | None = None,
    depth: int = 0,
) -> bool | None:
    """Statically evaluate safe boolean AST expressions (`not`, `and`/`or`, comparisons, scalar truthiness)."""
    if depth > 16:
        return None
    if isinstance(node, ast.Constant):
        if node.value is None:
            return False
        if isinstance(node.value, float) and not math.isfinite(node.value):
            return None
        if isinstance(node.value, (bool, int, float, str)):
            return bool(node.value)
        return None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        inner = _resolve_ast_bool(
            node.operand,
            env,
            aliases=aliases,
            scalars=scalars,
            path_vars=path_vars,
            path_str_vars=path_str_vars,
            depth=depth + 1,
        )
        return (not inner) if inner is not None else None
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            saw_none = False
            for val_node in node.values:
                b_val = _resolve_ast_bool(
                    val_node,
                    env,
                    aliases=aliases,
                    scalars=scalars,
                    path_vars=path_vars,
                    path_str_vars=path_str_vars,
                    depth=depth + 1,
                )
                if b_val is False:
                    return False
                if b_val is None:
                    saw_none = True
            return None if saw_none else True
        if isinstance(node.op, ast.Or):
            saw_none = False
            for val_node in node.values:
                b_val = _resolve_ast_bool(
                    val_node,
                    env,
                    aliases=aliases,
                    scalars=scalars,
                    path_vars=path_vars,
                    path_str_vars=path_str_vars,
                    depth=depth + 1,
                )
                if b_val is True:
                    return True
                if b_val is None:
                    saw_none = True
            return None if saw_none else False
        return None
    if isinstance(node, ast.Compare):
        if (
            _is_ast_path_obj(node.left, aliases=aliases, path_vars=path_vars)
            or _is_ast_platform_path_str(
                node.left, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
            )
            or any(
                _is_ast_path_obj(comp, aliases=aliases, path_vars=path_vars)
                or _is_ast_platform_path_str(
                    comp, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
                )
                for comp in node.comparators
            )
        ):
            return None
        def _resolve_cmp_operand(n: ast.AST) -> tuple[bool, Any]:
            if isinstance(n, ast.Constant):
                if n.value is None:
                    return (True, None)
                if isinstance(n.value, float) and not math.isfinite(n.value):
                    return (False, None)
                if isinstance(n.value, (bool, int, float, str)):
                    return (True, n.value)
                return (False, None)
            if isinstance(n, (ast.Tuple, ast.List, ast.Set)):
                if len(n.elts) > _MAX_AST_LOOP_UNROLL:
                    return (False, None)
                elts: list[Any] = []
                for elt in n.elts:
                    ok_e, v_e = _resolve_cmp_operand(elt)
                    if not ok_e:
                        return (False, None)
                    elts.append(v_e)
                if isinstance(n, ast.Tuple):
                    return (True, tuple(elts))
                if isinstance(n, ast.Set):
                    try:
                        return (True, set(elts))
                    except TypeError:
                        return (False, None)
                return (True, elts)
            s_val = _resolve_ast_scalar(n, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            if s_val is None:
                return (False, None)
            if isinstance(s_val, str) and "*" in s_val:
                return (False, None)
            return (True, s_val)

        ok_l, cur = _resolve_cmp_operand(node.left)
        if not ok_l:
            return None
        for op, comp in zip(node.ops, node.comparators):
            ok_r, nxt = _resolve_cmp_operand(comp)
            if not ok_r:
                return None
            step: bool | None = None
            try:
                if isinstance(op, ast.Eq):
                    step = bool(cur == nxt)
                elif isinstance(op, ast.NotEq):
                    step = bool(cur != nxt)
                elif isinstance(op, ast.Lt):
                    step = bool(cur < nxt)
                elif isinstance(op, ast.LtE):
                    step = bool(cur <= nxt)
                elif isinstance(op, ast.Gt):
                    step = bool(cur > nxt)
                elif isinstance(op, ast.GtE):
                    step = bool(cur >= nxt)
                elif isinstance(op, ast.In):
                    step = bool(cur in nxt)
                elif isinstance(op, ast.NotIn):
                    step = bool(cur not in nxt)
                elif isinstance(op, ast.Is):
                    if cur is None or nxt is None or isinstance(cur, bool) or isinstance(nxt, bool):
                        step = cur is nxt
                    elif type(cur) is not type(nxt):
                        step = False
                    else:
                        step = None
                elif isinstance(op, ast.IsNot):
                    if cur is None or nxt is None or isinstance(cur, bool) or isinstance(nxt, bool):
                        step = cur is not nxt
                    elif type(cur) is not type(nxt):
                        step = True
                    else:
                        step = None
                else:
                    return None
            except TypeError:
                return None
            if step is None:
                return None
            if not step:
                return False
            cur = nxt
        return True
    if _is_ast_path_obj(node, aliases=aliases, path_vars=path_vars) or _is_ast_platform_path_str(
        node, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
    ):
        return None
    sval = _resolve_ast_scalar(node, env, aliases=aliases, scalars=scalars, depth=depth + 1)
    if sval is not None:
        return bool(sval)
    return None


def _resolve_ast_path_expr(
    node: ast.AST,
    env: dict[str, str],
    *,
    aliases: dict[str, str] | None = None,
    scalars: dict[str, Any] | None = None,
    depth: int = 0,
) -> str | None:
    """Statically resolve AST path expressions (constants, vars, f-strings, Path /, os.path.join, +)."""
    if depth > 16:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for part in node.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                parts.append(part.value)
            elif isinstance(part, ast.FormattedValue):
                formatted = _resolve_formatted_value(
                    part, env, aliases=aliases, scalars=scalars, depth=depth + 1
                )
                parts.append(formatted if formatted is not None else "*")
            else:
                parts.append("*")
        joined = "".join(parts)
        if not joined or "\n" in joined or "\r" in joined:
            return None
        if "*" in joined:
            norm_j = joined.replace("\\", "/")
            has_sep = "/" in norm_j
            suf = Path(norm_j.replace("*", "x")).suffix.lower()
            has_suf = (suf in _PROTECTED_CMD_SUFFIXES) or bool(re.search(r"\.[A-Za-z0-9]{1,8}$", norm_j))
            if not (has_sep or has_suf):
                return None
        return joined
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Div):
            left = _resolve_ast_path_expr(node.left, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            right = _resolve_ast_path_expr(node.right, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            if left and right:
                return _join_path_parts([left, right])
            return None
        if isinstance(node.op, ast.Add):
            left = _resolve_ast_path_expr(node.left, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            right = _resolve_ast_path_expr(node.right, env, aliases=aliases, scalars=scalars, depth=depth + 1)
            if left is not None and right is not None:
                return left + right
            return None
    if isinstance(node, ast.Call):
        call_name = _ast_call_name(node.func, aliases)
        if call_name in _PATH_CTOR_NAMES or call_name in _PATH_JOIN_NAMES:
            if not node.args:
                return None
            seg_vals: list[str] = []
            for arg in node.args:
                val = _resolve_ast_path_expr(arg, env, aliases=aliases, scalars=scalars, depth=depth + 1)
                if val is None:
                    return None
                seg_vals.append(val)
            return _join_path_parts(seg_vals)
    return None


def _extract_quoted_string_candidates(code: str, *, root: Path | None = None) -> list[tuple[str, bool, bool]]:
    """Extract single-line path/suffix literals from quoted strings without trailing delimiters."""
    out: list[tuple[str, bool, bool]] = []
    for m in _QUOTED_STRING_RE.finditer(code):
        raw_s = m.group(1) if m.group(1) is not None else (m.group(2) or "")
        if not raw_s or "\n" in raw_s or "\r" in raw_s:
            continue
        s = raw_s.strip()
        if not s or _REMOTE_URL_RE.match(s) or s.startswith("-"):
            continue
        s_norm = s.replace("\\\\", "/") if "\\\\" in s else s
        if s_norm.lower() in _IO_MODE_STRINGS:
            continue
        suf = Path(s_norm.replace("\\", "/")).suffix.lower()
        has_sep = "/" in s_norm or "\\" in s_norm
        if (suf in _PROTECTED_CMD_SUFFIXES and s_norm != suf) or has_sep:
            out.append((s_norm, False, False))
    return _merge_candidate_tuples(out)


def _extract_rscript_inline_candidates(
    code: str, *, depth: int = 0, root: Path | None = None
) -> list[tuple[str, bool, bool]]:
    """Extract quoted path/suffix literals from Rscript `-e` / `--expr` code without executing it."""
    if not code.strip():
        return []
    return _extract_quoted_string_candidates(code, root=root)


def _extract_python_inline_candidates(
    code: str, *, depth: int = 0, root: Path | None = None
) -> list[tuple[str, bool, bool]]:
    """Statically parse `python -c` inline code via `ast` (never executing it) to extract artifact paths."""
    src = code.strip()
    if not src:
        return []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return _extract_quoted_string_candidates(src, root=root)

    out: list[tuple[str, bool, bool]] = []
    env: dict[str, str] = {}
    scalars: dict[str, Any] = {}
    path_vars: set[str] = set()
    path_str_vars: set[str] = set()
    aliases: dict[str, str] = {}

    def _res_path(n: ast.AST) -> str | None:
        return _resolve_ast_path_expr(n, env, aliases=aliases, scalars=scalars)

    def _res_scalar(n: ast.AST) -> str | int | float | bool | None:
        return _resolve_ast_scalar(n, env, aliases=aliases, scalars=scalars)

    def _purge_name(name: str) -> None:
        env.pop(name, None)
        scalars.pop(name, None)
        path_vars.discard(name)
        path_str_vars.discard(name)

    def _purge_target(tgt: ast.AST | None) -> None:
        if tgt is None:
            return
        if isinstance(tgt, ast.Name):
            _purge_name(tgt.id)
        elif isinstance(tgt, (ast.Tuple, ast.List)):
            for elt in tgt.elts:
                _purge_target(elt)

    def _bind_target(
        tgt: ast.AST, sval: Any, pval: str | None, *, is_path: bool = False, is_path_str: bool = False
    ) -> None:
        if isinstance(tgt, ast.Name):
            if pval is not None:
                env[tgt.id] = pval
            else:
                env.pop(tgt.id, None)
            if is_path:
                path_vars.add(tgt.id)
                path_str_vars.discard(tgt.id)
                scalars.pop(tgt.id, None)
            else:
                path_vars.discard(tgt.id)
                if is_path_str:
                    path_str_vars.add(tgt.id)
                else:
                    path_str_vars.discard(tgt.id)
                if sval is not None:
                    scalars[tgt.id] = sval
                else:
                    scalars.pop(tgt.id, None)
        else:
            _purge_target(tgt)

    def _emit_path(val: str | None, *, explicit_path: bool, is_dir: bool = False) -> None:
        if not val or "\n" in val or "\r" in val:
            return
        s = val.strip()
        if not s or s in {".", ".."} or _REMOTE_URL_RE.match(s) or s.startswith("-"):
            return
        if s.lower() in _IO_MODE_STRINGS:
            if explicit_path and root is not None:
                try:
                    if (root / s.replace("\\", "/")).is_file():
                        out.append((s, True, False))
                except OSError:
                    pass
            return
        if is_dir and "*" not in s and "?" not in s and not s.endswith(("/", "\\")):
            s = f"{s}/"
        out.append((s, False, explicit_path))

    def _kwarg_node(call: ast.Call, names: tuple[str, ...]) -> ast.AST | None:
        for kw in call.keywords:
            if kw.arg in names:
                return kw.value
        return None

    def _visit_display_arg(arg: ast.AST) -> None:
        """Inspect non-literal nested I/O calls inside display/logging calls without extracting bare message literals."""
        if isinstance(arg, ast.Constant):
            return
        if isinstance(arg, ast.JoinedStr):
            for part in arg.values:
                if isinstance(part, ast.FormattedValue):
                    _visit_display_arg(part.value)
            return
        if isinstance(arg, ast.BinOp) and isinstance(arg.op, (ast.Add, ast.Mod)):
            _visit_display_arg(arg.left)
            _visit_display_arg(arg.right)
            return
        _visit_expr(arg)

    def _visit_expr(node: ast.AST) -> None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value.strip()
            if s and "\n" not in s and "\r" not in s and not _REMOTE_URL_RE.match(s) and not s.startswith("-"):
                if s.lower() not in _IO_MODE_STRINGS:
                    suf = Path(s.replace("\\", "/")).suffix.lower()
                    if (suf in _PROTECTED_CMD_SUFFIXES and s != suf) or (("/" in s or "\\" in s) and not s.endswith(("/", "\\"))):
                        _emit_path(s, explicit_path=False)
            return

        if isinstance(node, ast.JoinedStr):
            resolved = _res_path(node)
            if resolved is not None:
                _emit_path(resolved, explicit_path=False)
            return

        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
            resolved = _res_path(node)
            if resolved is not None:
                suf = Path(resolved.replace("\\", "/")).suffix.lower()
                if "/" in resolved or "\\" in resolved or (suf in _PROTECTED_CMD_SUFFIXES and resolved != suf):
                    _emit_path(resolved, explicit_path=False)
                return
            for child in (node.left, node.right):
                if not isinstance(child, ast.Constant):
                    _visit_expr(child)
            return

        if isinstance(node, ast.Call):
            call_name = _ast_call_name(node.func, aliases)
            if call_name in _SUBPROCESS_CALL_NAMES:
                cmd_node = node.args[0] if node.args else _kwarg_node(node, ("args", "cmd"))
                if cmd_node is not None and depth < 3:
                    if isinstance(cmd_node, (ast.List, ast.Tuple)):
                        argv_items: list[str] = []
                        ok_all = True
                        for elt in cmd_node.elts:
                            r = _res_path(elt)
                            if r is None:
                                ok_all = False
                                break
                            argv_items.append(r)
                        if ok_all and argv_items:
                            out.extend(
                                _extract_structured_argv_candidates_ex(argv_items, root=root, depth=depth + 1)
                            )
                    else:
                        cmd_str = _res_path(cmd_node)
                        if cmd_str:
                            out.extend(_extract_command_candidates_ex(cmd_str, depth=depth + 1, root=root))
                cwd_node = _kwarg_node(node, ("cwd",))
                if cwd_node is not None:
                    cwd_val = _res_path(cwd_node)
                    if cwd_val and cwd_val not in {".", "..", "/"}:
                        _emit_path(cwd_val, explicit_path=True, is_dir=True)
            elif call_name in _DIR_ARG0_CALL_NAMES:
                p_node = node.args[0] if node.args else _kwarg_node(node, ("path", "top", "name"))
                if p_node is not None:
                    _emit_path(_res_path(p_node), explicit_path=True, is_dir=True)
            elif call_name in _DIR_TWO_ARG_CALL_NAMES:
                src_n = node.args[0] if len(node.args) >= 1 else _kwarg_node(node, ("src",))
                dst_n = node.args[1] if len(node.args) >= 2 else _kwarg_node(node, ("dst",))
                for n_dir in (src_n, dst_n):
                    if n_dir is not None:
                        _emit_path(_res_path(n_dir), explicit_path=True, is_dir=True)
            elif call_name in _PATH_CTOR_NAMES or call_name in _PATH_JOIN_NAMES:
                resolved = _res_path(node)
                if resolved is not None:
                    _emit_path(resolved, explicit_path=(call_name in _PATH_CTOR_NAMES))
                    return
                for arg in node.args:
                    if not isinstance(arg, ast.Constant):
                        _visit_expr(arg)
                return
            elif call_name in _ARG0_IO_CALL_NAMES:
                p_node = node.args[0] if node.args else _kwarg_node(
                    node,
                    ("file", "path", "fname", "filepath", "filepath_or_buffer", "path_or_buf", "filename", "database", "pathname"),
                )
                if p_node is not None:
                    _emit_path(_res_path(p_node), explicit_path=True)
            elif call_name in _ARG1_IO_CALL_NAMES:
                p_node = node.args[1] if len(node.args) >= 2 else _kwarg_node(
                    node, ("f", "file", "filename", "fp", "stream")
                )
                if p_node is not None:
                    _emit_path(_res_path(p_node), explicit_path=True)
            elif call_name in _BOTH_ARG_FILE_CALL_NAMES:
                src_n = node.args[0] if len(node.args) >= 1 else _kwarg_node(node, ("src",))
                dst_n = node.args[1] if len(node.args) >= 2 else _kwarg_node(node, ("dst",))
                for n_file in (src_n, dst_n):
                    if n_file is not None:
                        _emit_path(_res_path(n_file), explicit_path=True)
            elif isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                if attr in {"mkdir", "makedirs", "rmdir"}:
                    _emit_path(_res_path(node.func.value), explicit_path=True, is_dir=True)
                elif attr in _PATH_RECEIVER_ATTRS:
                    _emit_path(_res_path(node.func.value), explicit_path=True)
                elif attr in _PATH_RECEIVER_TARGET_ATTRS:
                    _emit_path(_res_path(node.func.value), explicit_path=True)
                    tgt_n = node.args[0] if node.args else _kwarg_node(node, ("target",))
                    if tgt_n is not None:
                        _emit_path(_res_path(tgt_n), explicit_path=True)
                elif attr in {"glob", "rglob"}:
                    base = _res_path(node.func.value)
                    pat_n = node.args[0] if node.args else _kwarg_node(node, ("pattern", "pathname"))
                    pat = _res_path(pat_n) if pat_n is not None else None
                    if pat:
                        pat_clean = pat.lstrip("/\\")
                        base_clean = base.rstrip("/\\") if base else ""
                        if attr == "rglob":
                            g = f"{base_clean}/**/{pat_clean}" if base else f"**/{pat_clean}"
                        else:
                            g = f"{base_clean}/{pat_clean}" if base else pat
                        _emit_path(g, explicit_path=True)
                elif attr in _METHOD_ARG0_IO_ATTRS:
                    p_node = node.args[0] if node.args else _kwarg_node(
                        node, ("fname", "path", "path_or_buf", "filepath_or_buffer", "file", "filename", "fp")
                    )
                    if p_node is not None:
                        _emit_path(_res_path(p_node), explicit_path=True)

            if isinstance(node.func, ast.Attribute):
                _visit_expr(node.func.value)
            else:
                _visit_expr(node.func)
            is_display_call = call_name in _DISPLAY_CALL_NAMES
            for arg in node.args:
                if is_display_call:
                    _visit_display_arg(arg)
                else:
                    _visit_expr(arg)
            for kw in node.keywords:
                if kw.arg in _PATH_KWARG_NAMES or not isinstance(kw.value, ast.Constant):
                    _visit_expr(kw.value)
            return

        if isinstance(node, ast.NamedExpr):
            _visit_expr(node.value)
            _purge_target(node.target)
            return

        for child in ast.iter_child_nodes(node):
            _visit_expr(child)

    def _visit_block(stmts: list[ast.stmt]) -> str | None:
        saw_maybe = False
        for s in stmts:
            sig = _visit_stmt(s)
            if sig == "maybe_exit":
                saw_maybe = True
            elif sig in {"break", "continue"}:
                return "maybe_exit" if saw_maybe else sig
        return "maybe_exit" if saw_maybe else None

    def _visit_stmt(stmt: ast.stmt) -> str | None:
        if isinstance(stmt, ast.Break):
            return "break"
        if isinstance(stmt, ast.Continue):
            return "continue"
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
            return None
        if isinstance(stmt, ast.ImportFrom):
            mod = stmt.module or ""
            for alias in stmt.names:
                local_name = alias.asname or alias.name
                aliases[local_name] = f"{mod}.{alias.name}" if mod else alias.name
            return None
        if isinstance(stmt, ast.Assign):
            _visit_expr(stmt.value)
            sval = _res_scalar(stmt.value)
            pval = sval if isinstance(sval, str) else _res_path(stmt.value)
            is_path = _is_ast_path_obj(stmt.value, aliases=aliases, path_vars=path_vars)
            is_path_str = (not is_path) and _is_ast_platform_path_str(
                stmt.value, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
            )
            for tgt in stmt.targets:
                _bind_target(tgt, sval, pval, is_path=is_path, is_path_str=is_path_str)
            return None
        if isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                _visit_expr(stmt.value)
                sval = _res_scalar(stmt.value)
                pval = sval if isinstance(sval, str) else _res_path(stmt.value)
                is_path = _is_ast_path_obj(stmt.value, aliases=aliases, path_vars=path_vars)
                is_path_str = (not is_path) and _is_ast_platform_path_str(
                    stmt.value, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
                )
                _bind_target(stmt.target, sval, pval, is_path=is_path, is_path_str=is_path_str)
            else:
                _purge_target(stmt.target)
            return None
        if isinstance(stmt, ast.AugAssign):
            _visit_expr(stmt.value)
            if isinstance(stmt.target, ast.Name):
                name = stmt.target.id
                rhs_s = _res_scalar(stmt.value)
                cur_s = scalars.get(name)
                if (
                    isinstance(cur_s, (int, float))
                    and not isinstance(cur_s, bool)
                    and isinstance(rhs_s, (int, float))
                    and not isinstance(rhs_s, bool)
                ):
                    new_s = _eval_numeric_binop(stmt.op, cur_s, rhs_s)
                    if new_s is not None:
                        scalars[name] = new_s
                        env.pop(name, None)
                    else:
                        _purge_name(name)
                elif name in env:
                    rhs = _res_path(stmt.value)
                    if rhs is not None and isinstance(stmt.op, ast.Add) and name not in path_vars:
                        joined = env[name] + rhs
                        env[name] = joined
                        scalars[name] = joined
                        if _is_ast_platform_path_str(
                            stmt.value, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
                        ):
                            path_str_vars.add(name)
                    elif rhs is not None and isinstance(stmt.op, ast.Div):
                        joined = _join_path_parts([env[name], rhs])
                        if joined is not None:
                            env[name] = joined
                            if name not in path_vars:
                                scalars[name] = joined
                                if _is_ast_platform_path_str(
                                    stmt.value, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
                                ):
                                    path_str_vars.add(name)
                        else:
                            _purge_name(name)
                    else:
                        _purge_name(name)
                else:
                    _purge_name(name)
            return None
        if isinstance(stmt, ast.Delete):
            for tgt in stmt.targets:
                _purge_target(tgt)
            return None
        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                _visit_expr(item.context_expr)
                _purge_target(item.optional_vars)
            return _visit_block(stmt.body)
        if isinstance(stmt, ast.If):
            _visit_expr(stmt.test)
            cond = _resolve_ast_bool(
                stmt.test, env, aliases=aliases, scalars=scalars, path_vars=path_vars, path_str_vars=path_str_vars
            )
            if cond is True:
                return _visit_block(stmt.body)
            if cond is False:
                return _visit_block(stmt.orelse)
            pre_env = dict(env)
            pre_scalars = dict(scalars)
            pre_path_vars = set(path_vars)
            pre_path_str_vars = set(path_str_vars)
            body_flow = _visit_block(stmt.body)
            body_env = dict(env)
            body_scalars = dict(scalars)
            body_path_vars = set(path_vars)
            body_path_str_vars = set(path_str_vars)
            env.clear()
            env.update(pre_env)
            scalars.clear()
            scalars.update(pre_scalars)
            path_vars.clear()
            path_vars.update(pre_path_vars)
            path_str_vars.clear()
            path_str_vars.update(pre_path_str_vars)
            else_flow = _visit_block(stmt.orelse)
            else_env = dict(env)
            else_scalars = dict(scalars)
            else_path_vars = set(path_vars)
            else_path_str_vars = set(path_str_vars)
            all_names = (
                set(pre_scalars)
                | set(body_scalars)
                | set(else_scalars)
                | set(pre_env)
                | set(body_env)
                | set(else_env)
                | pre_path_vars
                | body_path_vars
                | else_path_vars
                | pre_path_str_vars
                | body_path_str_vars
                | else_path_str_vars
            )
            for k in all_names:
                in_b = k in body_scalars or k in body_env
                in_e = k in else_scalars or k in else_env
                if (
                    in_b
                    and in_e
                    and (k in body_path_vars) == (k in else_path_vars)
                    and (k in body_path_str_vars) == (k in else_path_str_vars)
                    and type(body_scalars.get(k)) is type(else_scalars.get(k))
                    and body_scalars.get(k) == else_scalars.get(k)
                    and body_env.get(k) == else_env.get(k)
                ):
                    if k in body_env:
                        env[k] = body_env[k]
                    else:
                        env.pop(k, None)
                    if k in body_scalars:
                        scalars[k] = body_scalars[k]
                    else:
                        scalars.pop(k, None)
                    if k in body_path_vars:
                        path_vars.add(k)
                    else:
                        path_vars.discard(k)
                    if k in body_path_str_vars:
                        path_str_vars.add(k)
                    else:
                        path_str_vars.discard(k)
                else:
                    _purge_name(k)
            if body_flow in {"break", "continue", "maybe_exit"} or else_flow in {"break", "continue", "maybe_exit"}:
                return "maybe_exit"
            return None
        if isinstance(stmt, ast.For):
            _visit_expr(stmt.iter)
            unrolled = (
                _resolve_static_for_iter(stmt.iter, env, aliases=aliases, scalars=scalars)
                if isinstance(stmt.target, ast.Name)
                else None
            )
            if unrolled is not None and isinstance(stmt.target, ast.Name):
                broke = False
                uncertain_exit = False
                body_mutated = set().union(*(_collect_mutated_names(s) for s in stmt.body)) - {stmt.target.id}
                iter_is_path: list[bool] | None = None
                iter_is_path_str: list[bool] | None = None
                if isinstance(stmt.iter, (ast.Tuple, ast.List)) and len(stmt.iter.elts) == len(unrolled):
                    iter_is_path = [
                        _is_ast_path_obj(elt, aliases=aliases, path_vars=path_vars) for elt in stmt.iter.elts
                    ]
                    iter_is_path_str = [
                        _is_ast_platform_path_str(
                            elt, aliases=aliases, path_vars=path_vars, path_str_vars=path_str_vars
                        )
                        for elt in stmt.iter.elts
                    ]
                for idx_item, item in enumerate(unrolled):
                    _bind_target(
                        stmt.target,
                        item,
                        item if isinstance(item, str) else None,
                        is_path=bool(iter_is_path and iter_is_path[idx_item]),
                        is_path_str=bool(iter_is_path_str and iter_is_path_str[idx_item]),
                    )
                    body_flow = _visit_block(stmt.body)
                    if body_flow == "break":
                        broke = True
                        break
                    if body_flow == "maybe_exit":
                        uncertain_exit = True
                        for name in body_mutated:
                            _purge_name(name)
                if uncertain_exit:
                    mutated = _collect_mutated_names(stmt)
                    _purge_target(stmt.target)
                    for name in mutated:
                        _purge_name(name)
                    orelse_flow = _visit_block(stmt.orelse)
                    _purge_target(stmt.target)
                    for name in mutated:
                        _purge_name(name)
                    return "maybe_exit" if orelse_flow in {"break", "continue", "maybe_exit"} else None
                if not broke:
                    return _visit_block(stmt.orelse)
                return None
            mutated = _collect_mutated_names(stmt)
            for name in mutated:
                _purge_name(name)
            _visit_block(stmt.body)
            orelse_flow = _visit_block(stmt.orelse)
            for name in mutated:
                _purge_name(name)
            return "maybe_exit" if orelse_flow in {"break", "continue", "maybe_exit"} else None
        if isinstance(stmt, (ast.AsyncFor, ast.While)):
            _visit_expr(stmt.iter if isinstance(stmt, ast.AsyncFor) else stmt.test)
            mutated = _collect_mutated_names(stmt)
            for name in mutated:
                _purge_name(name)
            _visit_block(stmt.body)
            orelse_flow = _visit_block(stmt.orelse)
            for name in mutated:
                _purge_name(name)
            return "maybe_exit" if orelse_flow in {"break", "continue", "maybe_exit"} else None
        if isinstance(stmt, ast.Try) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
            body_flow = _visit_block(stmt.body)
            handler_flows = [_visit_block(h.body) for h in stmt.handlers]
            orelse_flow = _visit_block(stmt.orelse)
            final_flow = _visit_block(stmt.finalbody)
            if final_flow in {"break", "continue"}:
                return final_flow
            all_flows = [body_flow, *handler_flows, orelse_flow, final_flow]
            if any(f in {"break", "continue", "maybe_exit"} for f in all_flows):
                if not stmt.handlers and not stmt.orelse and final_flow is None and body_flow in {"break", "continue"}:
                    return body_flow
                return "maybe_exit"
            return None
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _visit_block(stmt.body)
            return None
        for child in ast.iter_child_nodes(stmt):
            _visit_expr(child)
        return None

    _visit_block(tree.body)
    return _merge_candidate_tuples(out)


def _extract_single_argv_token(
    tok: str,
    *,
    had_quotes: bool = False,
    is_subcmd_arg: bool = False,
    subcmd_kind: str = "shell",
    attached_subcmd_payload: str | None = None,
    allow_subcmd_flags: bool = True,
    skip_attached_short: bool = False,
    depth: int = 0,
    root: Path | None = None,
    structured_item: bool = False,
    after_double_dash: bool = False,
) -> list[tuple[str, bool, bool]]:
    """Extract `(candidate, existing_only, explicit_path)` tuples from a single argv token."""
    t = tok.strip()
    if not t:
        return []
    t_unwrapped = (
        _strip_matching_quotes(t)
        if (
            structured_item
            and not (is_subcmd_arg and subcmd_kind in {"python", "rscript"})
            and len(t) >= 2
            and t[0] == t[-1]
            and t[0] in {'"', "'"}
        )
        else t
    )
    if not is_subcmd_arg and (not t_unwrapped.startswith("-") or after_double_dash) and root is not None:
        try:
            if (root / t_unwrapped.replace("\\", "/")).exists():
                return [(t_unwrapped, False, False)]
        except OSError:
            pass
    if not after_double_dash and depth < 3 and is_subcmd_arg:
        if subcmd_kind == "python":
            return _extract_python_inline_candidates(t_unwrapped, depth=depth + 1, root=root)
        if subcmd_kind == "rscript":
            return _extract_rscript_inline_candidates(t_unwrapped, depth=depth + 1, root=root)
        return _extract_command_candidates_ex(t_unwrapped, depth=depth + 1, root=root)
    if not after_double_dash and depth < 3 and attached_subcmd_payload is not None:
        payload = (
            _strip_matching_quotes(attached_subcmd_payload.strip())
            if (structured_item and subcmd_kind == "shell")
            else attached_subcmd_payload.strip()
        )
        if not payload:
            return []
        if subcmd_kind == "python":
            if structured_item and len(payload) >= 2 and payload[0] == payload[-1] and payload[0] in {'"', "'"}:
                try:
                    mod = ast.parse(payload)
                    if (
                        len(mod.body) == 1
                        and isinstance(mod.body[0], ast.Expr)
                        and isinstance(mod.body[0].value, ast.Constant)
                        and isinstance(mod.body[0].value.value, str)
                    ):
                        payload = mod.body[0].value.value
                except SyntaxError:
                    payload = _strip_matching_quotes(payload)
            return _extract_python_inline_candidates(payload, depth=depth + 1, root=root)
        if subcmd_kind == "rscript":
            if structured_item:
                payload = _strip_matching_quotes(payload)
            return _extract_rscript_inline_candidates(payload, depth=depth + 1, root=root)
        if _token_resolves_existing(payload, root):
            return [(payload, False, False)]
        out_att = [(payload, False, False)]
        out_att.extend(_extract_command_candidates_ex(payload, depth=depth + 1, root=root))
        return out_att
    if "=" in t_unwrapped:
        lhs, rhs = t_unwrapped.split("=", 1)
        if _ASSIGN_LHS_RE.match(lhs):
            rhs_clean = _strip_matching_quotes(rhs.strip()) if structured_item else rhs.strip()
            out: list[tuple[str, bool, bool]] = []
            if rhs_clean:
                out.append((rhs_clean, False, False))
                if (
                    allow_subcmd_flags
                    and not after_double_dash
                    and depth < 3
                    and (
                        (lhs.lower() in _LONG_SUBCMD_FLAGS and not _token_resolves_existing(rhs_clean, root))
                        or _looks_like_subcommand(rhs_clean, root=root)
                    )
                ):
                    out.extend(_extract_command_candidates_ex(rhs_clean, depth=depth + 1, root=root))
            return out
    if t_unwrapped.startswith("-"):
        if after_double_dash:
            return [(t_unwrapped, False, False)]
        if root is not None:
            try:
                if (root / t_unwrapped.replace("\\", "/")).exists():
                    return [(t_unwrapped, False, False)]
            except OSError:
                pass
        m_short = None if skip_attached_short else _SHORT_ATTACHED_FLAG_RE.match(t_unwrapped)
        if m_short:
            attached = _strip_matching_quotes(m_short.group(1).strip()) if structured_item else m_short.group(1).strip()
            if attached:
                has_sep = "/" in attached or "\\" in attached
                return [(attached, not (structured_item and has_sep), False)]
        return [(t_unwrapped, True, False)]
    m_win = _WIN_SLASH_FLAG_RE.match(t_unwrapped)
    if m_win:
        win_rhs = _strip_matching_quotes(m_win.group(1).strip()) if structured_item else m_win.group(1).strip()
        if win_rhs:
            has_sep = "/" in win_rhs or "\\" in win_rhs
            return [(win_rhs, not (structured_item and has_sep), False)]
        return []
    out = [(t_unwrapped, False, False)]
    if (
        allow_subcmd_flags
        and not after_double_dash
        and (had_quotes or structured_item)
        and depth < 3
        and (
            _looks_like_subcommand(t_unwrapped, root=root)
            or (structured_item and _looks_like_shell_command_line(t_unwrapped, root=root))
        )
    ):
        out.extend(_extract_command_candidates_ex(t_unwrapped, depth=depth + 1, root=root))
    return out


def _extract_structured_argv_candidates_ex(
    seq: list[str], root: Path | None = None, *, depth: int = 0
) -> list[tuple[str, bool, bool]]:
    """Extract `(candidate, existing_only, explicit_path)` tuples from a pre-tokenized `list[str]` argv array."""
    cands: list[tuple[str, bool, bool]] = []
    tracker = _SubcmdTracker()
    after_double_dash = False
    items = [raw_item.strip() for raw_item in seq if raw_item.strip()]
    for idx, item in enumerate(items):
        if item == "--" and not after_double_dash:
            after_double_dash = tracker.handle_double_dash()
            continue
        tail_tokens: list[tuple[str, bool]] | None = None
        if not after_double_dash and tracker.mode in {"cmd_shell", "ps_shell"}:
            tail_tokens = []
            for k in range(idx + 1, len(items)):
                if items[k] in {"&&", "||", "|", ";"}:
                    break
                tail_tokens.append((items[k], True))
        allow_subcmd_flags = False if after_double_dash else tracker.allows_subcmd_flags()
        is_subcmd, subcmd_kind, attached_payload = (
            (False, "", None)
            if after_double_dash
            else tracker.step_ex(item, tail_tokens=tail_tokens)
        )
        skip_attached_short = False if after_double_dash else tracker.expect_subcmd
        cands.extend(
            _extract_single_argv_token(
                item,
                had_quotes=False,
                is_subcmd_arg=is_subcmd,
                subcmd_kind=subcmd_kind,
                attached_subcmd_payload=attached_payload,
                allow_subcmd_flags=allow_subcmd_flags,
                skip_attached_short=skip_attached_short,
                depth=depth,
                root=root,
                structured_item=True,
                after_double_dash=after_double_dash,
            )
        )
    return _merge_candidate_tuples(cands)


def _extract_structured_argv_candidates(seq: list[str], root: Path | None = None) -> list[tuple[str, bool]]:
    """Extract `(candidate, existing_only)` tuples from a pre-tokenized `list[str]` argv array."""
    return [(cand, eo) for cand, eo, _ep in _extract_structured_argv_candidates_ex(seq, root=root)]


def _extract_command_candidates_ex(
    raw: str, depth: int = 0, root: Path | None = None
) -> list[tuple[str, bool, bool]]:
    """Extract `(candidate, existing_only, explicit_path)` tuples via dual Windows and POSIX shell passes."""
    raw_stripped = raw.strip()
    if root is not None:
        m_whole = _WHOLE_FLAG_ASSIGN_RE.match(raw_stripped)
        if m_whole:
            whole_rhs = _strip_matching_quotes(m_whole.group(1).strip())
            try:
                if whole_rhs and (root / whole_rhs.replace("\\", "/")).exists():
                    return [(whole_rhs, False, False)]
            except OSError:
                pass

    win_tokens = _tokenize_windows_argv(raw)
    posix_tokens = _tokenize_posix_shell(raw)
    if not win_tokens and not posix_tokens:
        return []
    cands: list[tuple[str, bool, bool]] = []
    suppressed_posix_substrings: set[str] = set()
    multi_single_quotes = raw.count("'") >= 2

    # Pass 1: Windows CreateProcess / CommandLineToArgvW tokens (preserves literal &, ;, (, ), ')
    win_skip_until = -1
    win_tracker = _SubcmdTracker()
    win_after_dd = False
    for idx, (wtok, wquoted) in enumerate(win_tokens):
        if idx <= win_skip_until:
            continue
        if wtok in {"&&", "||", "|", ";", "&"} and not wquoted:
            win_tracker.reset()
            win_after_dd = False
            continue
        if wtok == "--" and not wquoted and not win_after_dd:
            win_after_dd = win_tracker.handle_double_dash()
            continue
        m_py_sq = _PYTHON_C_OPT_RE.match(wtok) if win_tracker.mode == "python" else None
        m_sh_sq = _POSIX_ATTACHED_C_SQ_RE.match(wtok) if win_tracker.mode == "posix_shell" else None
        sq_part: str | None = None
        if multi_single_quotes and not win_after_dd:
            if win_tracker.expect_subcmd and wtok.startswith("'"):
                sq_part = wtok
            elif m_py_sq is not None and m_py_sq.group(1).startswith("'"):
                sq_part = m_py_sq.group(1)
            elif m_sh_sq is not None:
                sq_part = m_sh_sq.group(1)
            elif win_tracker.mode == "rscript" and wtok.startswith("-e'"):
                sq_part = wtok[2:]
            elif win_tracker.mode == "rscript" and wtok.startswith("--expr='"):
                sq_part = wtok[7:]
        if sq_part is not None:
            if len(sq_part) > 1 and sq_part.endswith("'"):
                win_tracker.step_ex(wtok)
                continue
            close_j = next(
                (j for j in range(idx + 1, len(win_tokens)) if win_tokens[j][0].endswith("'")),
                -1,
            )
            if close_j != -1:
                span_joined = " ".join(win_tokens[k][0] for k in range(idx, close_j + 1))
                win_tracker.step_ex(span_joined)
                win_skip_until = close_j
                continue
        if multi_single_quotes and not wquoted and not _token_resolves_existing(wtok, root):
            if wtok.startswith("'") or "='" in wtok or ":'" in wtok:
                if wtok.endswith("'") and len(wtok) > 1 and not wtok.endswith("='") and not wtok.endswith(":'"):
                    if not win_after_dd:
                        win_tracker.step_ex(wtok.strip("'"))
                    continue
                close_j = next(
                    (
                        j
                        for j in range(idx + 1, len(win_tokens))
                        if win_tokens[j][0].endswith("'")
                    ),
                    -1,
                )
                if close_j != -1:
                    span_toks = [win_tokens[k][0] for k in range(idx, close_j + 1)]
                    span_joined = " ".join(span_toks)
                    q_pos = span_joined.find("'")
                    inner = span_joined[q_pos + 1 : -1] if q_pos != -1 and span_joined.endswith("'") else ""
                    inner_exists = _token_resolves_existing(inner, root) or (
                        "=" in span_joined[: q_pos + 1]
                        and _token_resolves_existing(span_joined.replace("'", ""), root)
                    )
                    has_flag_inside = any(
                        ("=" in t and _ASSIGN_LHS_RE.match(t.split("=", 1)[0]))
                        or bool(re.match(r"^--[A-Za-z]", t))
                        or bool(_SHORT_FLAGS_ONLY_RE.match(t))
                        or bool(_WIN_SLASH_FLAG_RE.match(t))
                        for t in span_toks[1:]
                    )
                    inner_first = inner.strip().split(None, 1)[0] if inner.strip() else ""
                    is_single_quoted_subcmd = (
                        not win_tracker.expect_subcmd
                        and bool(inner_first)
                        and _is_interpreter_token(inner_first)
                        and _looks_like_subcommand(inner, root=root)
                    ) or (
                        (win_after_dd or not win_tracker.allows_subcmd_flags())
                        and _looks_like_subcommand(inner, root=root)
                    )
                    if (
                        inner_exists
                        or win_tracker.expect_subcmd
                        or not has_flag_inside
                        or is_single_quoted_subcmd
                        or (
                            not any(_token_resolves_existing(t, root) for t in span_toks)
                            and _looks_like_subcommand(inner, root=root)
                        )
                    ):
                        if not win_after_dd:
                            win_tracker.step_ex(
                                span_joined.replace("'", "") if "=" in span_joined[: q_pos + 1] else (inner or wtok)
                            )
                        win_skip_until = close_j
                        continue
        if not wquoted and wtok.endswith("\\") and not wtok.endswith("\\\\") and idx + 1 < len(win_tokens):
            first_raw = wtok[:-1]
            if "=" in first_raw:
                _lhs, _rhs = first_raw.split("=", 1)
                if _ASSIGN_LHS_RE.match(_lhs):
                    first_raw = _rhs
            if not ("\\" in first_raw and "/" not in first_raw):
                dir_try = first_raw.replace("\\", "/")
                is_existing_dir = False
                if root is not None:
                    try:
                        is_existing_dir = (root / dir_try).is_dir()
                    except OSError:
                        is_existing_dir = False
                chain_parts = [wtok[:-1]]
                j = idx + 1
                while j < len(win_tokens) and not win_tokens[j][1]:
                    ntok = win_tokens[j][0]
                    is_cont = ntok.endswith("\\") and not ntok.endswith("\\\\")
                    is_existing_ntok = False
                    if is_cont:
                        ntok_body = ntok[:-1]
                        if ("/" in ntok_body or "\\" in ntok_body) and root is not None:
                            try:
                                is_existing_ntok = (root / ntok_body.replace("\\", "/")).is_dir()
                            except OSError:
                                is_existing_ntok = False
                    elif is_existing_dir:
                        is_existing_ntok = ("/" in ntok or "\\" in ntok) and _token_resolves_existing(ntok, root)
                    if (
                        ntok.startswith("--")
                        or bool(re.match(r"^-[A-Za-z]+$", ntok))
                        or ("=" in ntok and bool(_ASSIGN_LHS_RE.match(ntok.split("=", 1)[0])))
                        or bool(_WIN_SLASH_FLAG_RE.match(ntok))
                        or ntok in _SHELL_DELIMS
                        or ntok in {"&&", "||"}
                        or is_existing_ntok
                    ):
                        break
                    if is_cont:
                        chain_parts.append(ntok[:-1])
                        j += 1
                        continue
                    chain_parts.append(ntok)
                    j += 1
                    break
                if len(chain_parts) > 1:
                    merged_tok = " ".join(chain_parts)
                    merged_path = merged_tok.replace("\\", "/")
                    if "=" in merged_path:
                        _l, _r = merged_path.split("=", 1)
                        if _ASSIGN_LHS_RE.match(_l):
                            merged_path = _r
                    merged_exists = False
                    if root is not None:
                        try:
                            merged_exists = (root / merged_path).exists()
                        except OSError:
                            pass
                    if not is_existing_dir or merged_exists:
                        allow_subcmd_flags = False if win_after_dd else win_tracker.allows_subcmd_flags()
                        is_subcmd, subcmd_kind, attached_payload = (
                            (False, "", None) if win_after_dd else win_tracker.step_ex(merged_tok)
                        )
                        skip_attached_short = False if win_after_dd else win_tracker.expect_subcmd
                        cands.extend(
                            _extract_single_argv_token(
                                merged_tok,
                                had_quotes=False,
                                is_subcmd_arg=is_subcmd,
                                subcmd_kind=subcmd_kind,
                                attached_subcmd_payload=attached_payload,
                                allow_subcmd_flags=allow_subcmd_flags,
                                skip_attached_short=skip_attached_short,
                                depth=depth,
                                root=root,
                                after_double_dash=win_after_dd,
                            )
                        )
                        win_skip_until = j - 1
                        continue

        win_tail: list[tuple[str, bool]] | None = None
        if not win_after_dd and win_tracker.mode in {"cmd_shell", "ps_shell"}:
            win_tail = []
            for k in range(idx + 1, len(win_tokens)):
                nt, nq = win_tokens[k]
                if not nq and nt in {"&&", "||", "|", ";", "&"}:
                    break
                win_tail.append((nt, nq))
        allow_subcmd_flags = False if win_after_dd else win_tracker.allows_subcmd_flags()
        is_subcmd, subcmd_kind, attached_payload = (
            (False, "", None)
            if win_after_dd
            else win_tracker.step_ex(wtok, tail_tokens=win_tail)
        )
        skip_attached_short = False if win_after_dd else win_tracker.expect_subcmd
        wcands = _extract_single_argv_token(
            wtok,
            had_quotes=wquoted,
            is_subcmd_arg=is_subcmd,
            subcmd_kind=subcmd_kind,
            attached_subcmd_payload=attached_payload,
            allow_subcmd_flags=allow_subcmd_flags,
            skip_attached_short=skip_attached_short,
            depth=depth,
            root=root,
            after_double_dash=win_after_dd,
        )
        cands.extend(wcands)
        if not wquoted and any(ch in wtok for ch in _WIN_LEGAL_SHELL_CHARS) and root is not None:
            for wc, _eo, _ep in wcands:
                try:
                    if (root / wc.replace("\\", "/")).exists():
                        for frag in re.split(r"[&;()]+", wc):
                            fs = frag.strip()
                            if fs and fs != wc:
                                suppressed_posix_substrings.add(fs)
                except OSError:
                    pass

    # Pass 2: POSIX / hybrid shell tokens
    pos_tracker = _SubcmdTracker()
    pos_after_dd = False
    for pidx, (ptok, pquoted, cmd_reset) in enumerate(posix_tokens):
        if cmd_reset:
            pos_tracker.reset()
            pos_after_dd = False
        if ptok == "--" and not pquoted and not pos_after_dd:
            pos_after_dd = pos_tracker.handle_double_dash()
            continue
        pos_tail: list[tuple[str, bool]] | None = None
        if not pos_after_dd and pos_tracker.mode in {"cmd_shell", "ps_shell"}:
            pos_tail = []
            for k in range(pidx + 1, len(posix_tokens)):
                nt, nq, ncr = posix_tokens[k]
                if ncr:
                    break
                pos_tail.append((nt, nq))
        allow_subcmd_flags = False if pos_after_dd else pos_tracker.allows_subcmd_flags()
        is_subcmd, subcmd_kind, attached_payload = (
            (False, "", None)
            if pos_after_dd
            else pos_tracker.step_ex(ptok, tail_tokens=pos_tail)
        )
        skip_attached_short = False if pos_after_dd else pos_tracker.expect_subcmd
        pcands = _extract_single_argv_token(
            ptok,
            had_quotes=pquoted,
            is_subcmd_arg=is_subcmd,
            subcmd_kind=subcmd_kind,
            attached_subcmd_payload=attached_payload,
            allow_subcmd_flags=allow_subcmd_flags,
            skip_attached_short=skip_attached_short,
            depth=depth,
            root=root,
            after_double_dash=pos_after_dd,
        )
        for pc, peo, pep in pcands:
            if not pquoted and pc in suppressed_posix_substrings:
                continue
            cands.append((pc, peo, pep))

    return _merge_candidate_tuples(cands)


def _extract_command_candidates(raw: str, depth: int = 0, root: Path | None = None) -> list[tuple[str, bool]]:
    """Extract `(candidate, existing_only)` tuples via dual Windows CommandLineToArgvW and POSIX shell passes."""
    return [(cand, eo) for cand, eo, _ep in _extract_command_candidates_ex(raw, depth=depth, root=root)]


def _compile_workspace_glob_regexes(raw_pat: str, root: Path) -> list[re.Pattern[str]]:
    """Translate a declared workspace glob pattern into normalized POSIX regexes."""
    norm = raw_pat.strip().replace("\\", "/")
    if Path(norm).is_absolute() or re.match(r"^[a-zA-Z]:/", norm):
        norm_ci_full = os.path.normcase(norm).replace("\\", "/")
        root_prefix = os.path.normcase(str(root)).replace("\\", "/").rstrip("/") + "/"
        if not norm_ci_full.startswith(root_prefix):
            return []
        norm = norm[len(root_prefix):]
    while norm.startswith("./"):
        norm = norm[2:]
    norm = re.sub(r"/+", "/", norm).rstrip("/")
    if not norm:
        return []
    norm = posixpath.normpath(norm)
    if norm in {"", ".", "*"} or norm == ".." or norm.startswith("../") or norm.startswith("/") or norm.startswith("**"):
        return []
    norm_ci = os.path.normcase(norm).replace("\\", "/")

    def _to_rx(p: str, *, literal_brackets: bool) -> re.Pattern[str] | None:
        out: list[str] = ["^"]
        i = 0
        n = len(p)
        while i < n:
            if p[i : i + 3] == "**/":
                out.append("(?:.+/)?")
                i += 3
            elif p[i : i + 3] == "/**":
                out.append("(?:/.*)?")
                i += 3
            elif p[i : i + 2] == "**":
                out.append(".*")
                i += 2
            elif p[i] == "*":
                out.append("[^/]*")
                i += 1
            elif p[i] == "?":
                out.append("[^/]")
                i += 1
            elif p[i] == "[" and not literal_brackets:
                j = p.find("]", i + 1)
                if j != -1 and j > i + 1:
                    inner = p[i + 1 : j]
                    if inner.startswith("!"):
                        inner = "^" + inner[1:]
                    inner = inner.replace("--", r"\-\-")
                    out.append("[" + inner + "]")
                    i = j + 1
                else:
                    out.append(re.escape("["))
                    i += 1
            else:
                out.append(re.escape(p[i]))
                i += 1
        out.append("$")
        try:
            return re.compile("".join(out))
        except re.error:
            return None

    rxs = [rx for rx in (_to_rx(norm_ci, literal_brackets=False),) if rx is not None]
    if "[" in norm_ci and "]" in norm_ci:
        lit_rx = _to_rx(norm_ci, literal_brackets=True)
        if lit_rx is not None:
            rxs.append(lit_rx)
    return rxs


def _rel_display(path: Path, resolved_root: Path) -> str:
    try:
        return str(path.resolve().relative_to(resolved_root)).replace("\\", "/")
    except (OSError, ValueError):
        return str(path).replace("\\", "/")


def _safe_under_root(candidate: str | Path, resolved_root: Path) -> tuple[Path | None, str | None]:
    raw = Path(candidate)
    target = raw if raw.is_absolute() else (resolved_root / raw)
    if _is_linked_or_escaped(target, resolved_root):
        return None, "path escapes workspace or traverses symlink/junction"
    try:
        resolved = target.resolve()
        resolved.relative_to(resolved_root)
    except (OSError, ValueError):
        return None, "path escapes workspace root"
    return resolved, None


def _parse_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
        return fval if math.isfinite(fval) else None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or stripped.lower() in _NULL_STRINGS or stripped.lower() in _NONFINITE_STRINGS:
            return None
        try:
            fval = float(stripped)
            return fval if math.isfinite(fval) else None
        except ValueError:
            return None
    return None


def _is_nonfinite_token(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, str):
        return value.strip().lower() in _NONFINITE_STRINGS
    return False


def _is_null_token(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in _NULL_STRINGS
    return False


def _make_finding(gate: str, severity: str, code: str, target: str, message: str) -> dict[str, str]:
    return {
        "gate": gate,
        "severity": severity,
        "code": code,
        "target": " ".join(str(target).splitlines()),
        "message": " ".join(str(message).splitlines()),
    }


def _split_bucket_and_cohort(stem_lower: str) -> tuple[str, str] | None:
    m = _SPLIT_STEM_RE.match(stem_lower)
    if not m:
        return None
    prefix = (m.group(1) or "").strip("._-")
    tok = m.group(2)
    bucket = "train" if tok == "train" else ("val" if tok in {"val", "valid", "validation", "dev"} else "test")
    return bucket, prefix


def _classify_split_value(raw_label: str) -> str:
    low = raw_label.strip().lower()
    if re.search(r"(?:^|[._-])train(?:$|[._-])", low):
        return "train"
    if re.search(r"(?:^|[._-])(val|valid|validation|dev)(?:$|[._-])", low):
        return "val"
    if re.search(r"(?:^|[._-])(test|holdout)(?:$|[._-])", low):
        return "test"
    return low


def _discover_table_rows(path: Path) -> tuple[list[str], list[dict[str, Any]], str | None]:
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        delim = "\t" if suffix == ".tsv" else ","
        try:
            with path.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh, delimiter=delim)
                if not reader.fieldnames:
                    return [], [], "empty file or missing header row"
                cols = [c.strip() for c in reader.fieldnames if c is not None]
                rows = [{(k or "").strip(): v for k, v in row.items()} for row in reader]
                return cols, rows, None
        except (OSError, UnicodeError, csv.Error) as exc:
            return [], [], f"unreadable ({type(exc).__name__}: {exc})"

    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return [], [], f"unreadable ({type(exc).__name__})"

    if suffix == ".jsonl":
        rows: list[dict[str, Any]] = []
        for idx, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                return [], [], f"invalid JSONL at line {idx}: {exc.msg}"
            if not isinstance(obj, dict):
                return [], [], f"JSONL line {idx} must be an object"
            rows.append(obj)
        cols = list(dict.fromkeys(k for r in rows for k in r.keys()))
        return cols, rows, None

    if suffix == ".json":
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            return [], [], f"invalid JSON: {exc.msg}"
        if isinstance(obj, list):
            dict_rows = [r for r in obj if isinstance(r, dict)]
            if len(dict_rows) != len(obj):
                return [], [], "JSON array rows must be objects"
            cols = list(dict.fromkeys(k for r in dict_rows for k in r.keys()))
            return cols, dict_rows, None
        if isinstance(obj, dict):
            for key in ("rows", "records", "data", "items"):
                if isinstance(obj.get(key), list):
                    raw_rows = obj[key]
                    dict_rows = [r for r in raw_rows if isinstance(r, dict)]
                    if len(dict_rows) != len(raw_rows):
                        return [], [], "JSON array rows must be objects"
                    cols = list(dict.fromkeys(k for r in dict_rows for k in r.keys()))
                    return cols, dict_rows, None
            return list(obj.keys()), [obj], None
        return [], [], "unsupported JSON root type"

    return [], [], f"unsupported dataset format ({suffix})"


def _collect_data_specs(
    root: Path,
    data_dict: dict[str, Any],
    explicit_data: list[Path] | None,
    findings: list[dict[str, str]],
) -> tuple[list[tuple[Path, dict[str, Any]]], set[Path]]:
    specs: list[tuple[Path, dict[str, Any]]] = []
    seen: set[Path] = set()
    manifest_meta_by_path: dict[Path, dict[str, Any]] = {}

    def _register_manifest_entry(raw_path: str, meta: dict[str, Any]) -> None:
        if _REMOTE_URL_RE.match(raw_path):
            return
        safe_p, err = _safe_under_root(raw_path, root)
        if err or safe_p is None:
            if not explicit_data:
                findings.append(_make_finding("DATA", "FAIL", "DATA.PATH_ESCAPE", raw_path, err or "unsafe path"))
            return
        if safe_p.is_dir():
            for pat in ("*.csv", "*.tsv", "*.jsonl", "*.json"):
                for child in sorted(safe_p.glob(pat)):
                    if child.is_file() and not _is_linked_or_escaped(child, root):
                        manifest_meta_by_path[child.resolve()] = meta
                        if not explicit_data and child.resolve() not in seen:
                            seen.add(child.resolve())
                            specs.append((child.resolve(), meta))
            return
        if not safe_p.exists() or not safe_p.is_file():
            if not explicit_data:
                findings.append(_make_finding("DATA", "FAIL", "DATA.MISSING_FILE", raw_path, "declared dataset missing"))
            return
        manifest_meta_by_path[safe_p] = meta
        if not explicit_data and safe_p not in seen:
            seen.add(safe_p)
            specs.append((safe_p, meta))

    for section_key in ("datasets", "files", "sources", "tables"):
        items = data_dict.get(section_key)
        if isinstance(items, list):
            for entry in items:
                if isinstance(entry, dict) and (entry.get("path") or entry.get("location")):
                    _register_manifest_entry(str(entry.get("path") or entry.get("location")), entry)
                elif isinstance(entry, str):
                    _register_manifest_entry(entry, {})
        elif isinstance(items, dict):
            for key, entry in items.items():
                if isinstance(entry, dict) and (entry.get("path") or entry.get("location")):
                    _register_manifest_entry(str(entry.get("path") or entry.get("location")), entry)
                elif isinstance(entry, str):
                    _register_manifest_entry(entry, {"name": str(key)})

    if explicit_data:
        for p in explicit_data:
            safe_p, err = _safe_under_root(p, root)
            if err or safe_p is None:
                findings.append(_make_finding("DATA", "FAIL", "DATA.PATH_ESCAPE", str(p), err or "unsafe path"))
                continue
            if not safe_p.exists() or not safe_p.is_file():
                findings.append(_make_finding("DATA", "FAIL", "DATA.MISSING_FILE", str(p), "explicit dataset missing"))
                continue
            if safe_p not in seen:
                seen.add(safe_p)
                specs.append((safe_p, manifest_meta_by_path.get(safe_p, {})))
        return specs, seen

    data_dir = root / "data"
    if data_dir.is_dir() and not _is_linked_or_escaped(data_dir, root):
        for pat in ("*.csv", "*.tsv", "*.jsonl", "*.json"):
            for child in sorted(data_dir.glob(pat)):
                if child.is_file() and not _is_linked_or_escaped(child, root):
                    res = child.resolve()
                    if res not in seen:
                        seen.add(res)
                        specs.append((res, manifest_meta_by_path.get(res, {})))
    return specs, seen


def _find_col(cols: list[str], preferred: str | None, fallbacks: tuple[str, ...]) -> str | None:
    lower_map = {c.lower(): c for c in cols}
    if preferred and preferred.lower() in lower_map:
        return lower_map[preferred.lower()]
    for cand in fallbacks:
        if cand in lower_map:
            return lower_map[cand]
    return None


def _check_data_gate(
    root: Path,
    data_dict: dict[str, Any],
    explicit_data: list[Path] | None,
    initial_findings: list[dict[str, str]],
) -> tuple[str, str, list[dict[str, str]], dict[str, Any]]:
    findings: list[dict[str, str]] = list(initial_findings)
    specs, seen_files = _collect_data_specs(root, data_dict, explicit_data, findings)
    if not specs and not findings:
        return "SKIP", "no datasets declared or found under data/", findings, {"datasets": [], "paths": set()}

    dataset_stats: list[dict[str, Any]] = []
    # cohort_prefix -> bucket (train|val|test) -> set of IDs
    cohort_splits: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for path, meta in specs:
        rel = _rel_display(path, root)
        cols, rows, err = _discover_table_rows(path)
        if err:
            findings.append(_make_finding("DATA", "FAIL", "DATA.UNREADABLE", rel, err))
            continue
        if not rows:
            findings.append(_make_finding("DATA", "FAIL", "DATA.EMPTY_DATASET", rel, "0 data rows"))
            continue

        declared_n = meta.get("n_rows") or meta.get("rows") or meta.get("n")
        if isinstance(declared_n, int) and not isinstance(declared_n, bool) and declared_n >= 0 and len(rows) != declared_n:
            findings.append(
                _make_finding(
                    "DATA",
                    "FAIL",
                    "DATA.ROW_COUNT_MISMATCH",
                    rel,
                    f"actual {len(rows)} rows != declared {declared_n}",
                )
            )

        id_col = _find_col(cols, meta.get("id_column") or meta.get("primary_key"), _ID_CANDIDATES)
        split_col = _find_col(cols, meta.get("split_column"), _SPLIT_CANDIDATES)

        if id_col:
            seen_ids = [str(r.get(id_col)).strip() for r in rows if not _is_null_token(r.get(id_col))]
            stem_info = _split_bucket_and_cohort(path.stem.lower())
            if stem_info:
                bucket, cohort = stem_info
                cohort_splits[cohort][bucket].update(seen_ids)

            if split_col:
                split_groups: dict[str, set[str]] = defaultdict(set)
                same_split_dups = 0
                for r in rows:
                    raw_iv = r.get(id_col)
                    raw_sv = r.get(split_col)
                    if _is_null_token(raw_iv) or _is_null_token(raw_sv):
                        continue
                    iv = str(raw_iv).strip()
                    sv = _classify_split_value(str(raw_sv))
                    if iv in split_groups[sv]:
                        same_split_dups += 1
                    split_groups[sv].add(iv)
                if same_split_dups:
                    findings.append(
                        _make_finding(
                            "DATA",
                            "FAIL",
                            "DATA.DUPLICATE_ID",
                            rel,
                            f"{same_split_dups} duplicate {id_col!r} inside same split",
                        )
                    )
                for g1, g2 in itertools.combinations(sorted(split_groups.keys()), 2):
                    overlap = split_groups[g1] & split_groups[g2]
                    if overlap:
                        findings.append(
                            _make_finding(
                                "DATA",
                                "FAIL",
                                "DATA.SPLIT_LEAKAGE",
                                rel,
                                f"{len(overlap)} shared {id_col} across {g1} & {g2}",
                            )
                        )
            else:
                dups = [k for k, c in Counter(seen_ids).items() if c > 1]
                if dups:
                    findings.append(
                        _make_finding(
                            "DATA",
                            "FAIL",
                            "DATA.DUPLICATE_ID",
                            rel,
                            f"{len(dups)} duplicate {id_col!r} value(s)",
                        )
                    )

        for col in cols:
            vals = [r.get(col) for r in rows]
            nonfinite_cnt = sum(1 for v in vals if _is_nonfinite_token(v))
            if nonfinite_cnt > 0:
                findings.append(
                    _make_finding(
                        "DATA",
                        "FAIL",
                        "DATA.NONFINITE_VALUES",
                        f"{rel}:{col}",
                        f"{nonfinite_cnt} NaN/Inf value(s) in column {col!r}",
                    )
                )
            non_null = [str(v).strip() for v in vals if not _is_null_token(v)]
            if not non_null and nonfinite_cnt == 0:
                findings.append(
                    _make_finding("DATA", "WARN", "DATA.ALL_NULL_COLUMN", f"{rel}:{col}", f"column {col!r} is 100% null")
                )
            elif non_null and len(rows) >= 3 and len(set(non_null)) == 1 and col not in {split_col, id_col}:
                findings.append(
                    _make_finding("DATA", "WARN", "DATA.CONSTANT_COLUMN", f"{rel}:{col}", f"column {col!r} has zero variance")
                )

        dataset_stats.append(
            {
                "path": rel,
                "abs_path": path,
                "rows": len(rows),
                "cols": len(cols),
                "mtime": path.stat().st_mtime,
                "is_split": _split_bucket_and_cohort(path.stem.lower()) is not None,
            }
        )

    for cohort, buckets in sorted(cohort_splits.items()):
        for b1, b2 in (("train", "val"), ("train", "test"), ("val", "test")):
            overlap = buckets.get(b1, set()) & buckets.get(b2, set())
            if overlap:
                scope_label = f"data/{cohort}_*" if cohort else "data/*"
                findings.append(
                    _make_finding(
                        "DATA",
                        "FAIL",
                        "DATA.SPLIT_LEAKAGE",
                        scope_label,
                        f"{len(overlap)} shared ID(s) across {b1} & {b2} split files",
                    )
                )

    status = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else ("WARN" if findings else "PASS")
    if findings:
        summary = findings[0]["message"]
    else:
        total_rows = sum(d["rows"] for d in dataset_stats)
        summary = f"{len(dataset_stats)} dataset(s) verified ({total_rows} rows)"
    return status, summary, findings, {"datasets": dataset_stats, "paths": seen_files}


def _walk_numeric_nodes(obj: Any, prefix: str, sink: list[tuple[str, dict[str, Any]]]) -> None:
    if isinstance(obj, dict):
        sink.append((prefix, obj))
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                _walk_numeric_nodes(v, f"{prefix}.{k}" if prefix else str(k), sink)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            if isinstance(item, (dict, list)):
                _walk_numeric_nodes(item, f"{prefix}[{idx}]", sink)


def _check_stats_gate(
    root: Path,
    exp_matrix: dict[str, Any],
    data_dict: dict[str, Any],
    data_ctx: dict[str, Any],
    run_files: list[Path],
    explicit_results: list[Path] | None,
) -> tuple[str, str, list[dict[str, str]], dict[str, list[float]], dict[str, dict[str, list[float]]], set[Path]]:
    findings: list[dict[str, str]] = []
    result_files: list[Path] = []
    seen: set[Path] = set()
    flat_metrics: dict[str, list[float]] = defaultdict(list)
    by_source_metrics: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))

    def _add_res(raw_path: str | Path) -> None:
        safe_p, err = _safe_under_root(raw_path, root)
        if err or safe_p is None:
            findings.append(_make_finding("STATS", "FAIL", "STATS.PATH_ESCAPE", str(raw_path), err or "unsafe path"))
            return
        if not safe_p.exists() or not safe_p.is_file():
            if explicit_results:
                findings.append(_make_finding("STATS", "FAIL", "STATS.MISSING_FILE", str(raw_path), "explicit result file missing"))
            return
        if safe_p not in seen:
            seen.add(safe_p)
            result_files.append(safe_p)

    if explicit_results:
        for p in explicit_results:
            _add_res(p)
    else:
        for exp in exp_matrix.get("experiments", []) if isinstance(exp_matrix.get("experiments"), list) else []:
            if not isinstance(exp, dict):
                continue
            status_str = str(exp.get("status") or "").strip().lower()
            if status_str not in _COMPLETE_STATUSES:
                continue
            for key in ("output_path", "result_path", "metrics_path"):
                val = exp.get(key)
                if isinstance(val, str) and val.lower().endswith((".json", ".csv", ".tsv")):
                    _add_res(val)
            for item in exp.get("outputs", []) if isinstance(exp.get("outputs"), list) else []:
                if isinstance(item, str) and item.lower().endswith((".json", ".csv", ".tsv")):
                    _add_res(item)
        for rf in run_files:
            if _is_linked_or_escaped(rf, root):
                continue
            try:
                receipt = json.loads(rf.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if isinstance(receipt, dict) and isinstance(receipt.get("outputs"), list):
                for out in receipt["outputs"]:
                    rel = out.get("path") if isinstance(out, dict) else out
                    if isinstance(rel, str) and rel.lower().endswith((".json", ".csv", ".tsv")):
                        _add_res(rel)
        res_dir = root / "results"
        if res_dir.is_dir() and not _is_linked_or_escaped(res_dir, root):
            for pat in ("*.json", "*.csv", "*.tsv"):
                for child in sorted(res_dir.glob(pat)):
                    if child.is_file() and not _is_linked_or_escaped(child, root):
                        _add_res(child.relative_to(root))

    sources: list[tuple[str, Any, bool]] = []
    for rp in result_files:
        rel = _rel_display(rp, root)
        if rp.suffix.lower() == ".json":
            try:
                loaded = json.loads(rp.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                findings.append(_make_finding("STATS", "FAIL", "STATS.UNREADABLE", rel, f"invalid/unreadable JSON ({exc})"))
                continue
            if loaded is None or loaded == {} or loaded == []:
                findings.append(_make_finding("STATS", "WARN", "STATS.EMPTY_METRICS", rel, "result JSON contains no metrics"))
                continue
            sources.append((rel, loaded, True))
        else:
            _cols, rows, err = _discover_table_rows(rp)
            if err:
                findings.append(_make_finding("STATS", "FAIL", "STATS.UNREADABLE", rel, err))
                continue
            if not rows:
                findings.append(_make_finding("STATS", "WARN", "STATS.EMPTY_METRICS", rel, "result table has 0 data rows"))
                continue
            sources.append((rel, rows, True))

    exp_list = exp_matrix.get("experiments")
    if isinstance(exp_list, list) and exp_list:
        exp_nodes: list[tuple[str, dict[str, Any]]] = []
        _walk_numeric_nodes(exp_list, "", exp_nodes)
        if any(str(k).lower() in _STAT_HINT_KEYS for _p, node in exp_nodes for k in node.keys()):
            sources.append((".research/experiment_matrix.yml", exp_list, False))

    if not sources and not findings:
        return "SKIP", "no result files or experiment metrics found", findings, flat_metrics, by_source_metrics, seen

    declared_n: int | None = None
    n_total_raw = data_dict.get("n_total")
    if isinstance(n_total_raw, int) and not isinstance(n_total_raw, bool):
        declared_n = int(n_total_raw)
    elif len(data_ctx.get("datasets", [])) == 1 and not data_ctx["datasets"][0]["is_split"]:
        declared_n = int(data_ctx["datasets"][0]["rows"])

    pvals_found = 0
    has_uncertainty_note = False
    has_mult_adj = False
    metric_hits = 0

    for src_label, payload, is_file_source in sources:
        nodes: list[tuple[str, dict[str, Any]]] = []
        _walk_numeric_nodes(payload, "", nodes)
        src_hits = 0
        for sub_path, d in nodes:
            loc = f"{src_label}:{sub_path}" if sub_path else src_label
            lower_keys = {str(k).lower(): k for k in d.keys()}

            for lk, orig_k in lower_keys.items():
                val = d[orig_k]
                if _is_nonfinite_token(val):
                    src_hits += 1
                    findings.append(
                        _make_finding("STATS", "FAIL", "STATS.NONFINITE_METRIC", f"{loc}.{orig_k}", f"non-finite value {val!r}")
                    )
                    continue
                fval = _parse_float(val)
                if fval is None:
                    continue
                if lk in _STAT_HINT_KEYS:
                    src_hits += 1
                flat_metrics[lk].append(fval)
                by_source_metrics[src_label][lk].append(fval)
                if lk in _UNIT_INTERVAL_KEYS:
                    if not (0.0 <= fval <= 1.0):
                        findings.append(
                            _make_finding("STATS", "FAIL", "STATS.OUT_OF_RANGE", f"{loc}.{orig_k}", f"{orig_k}={fval} outside [0, 1]")
                        )
                    if lk in {"p", "p_value", "pval"}:
                        pvals_found += 1
                    if lk in {"p_adj", "padj", "q_value", "qval", "fdr"}:
                        has_mult_adj = True
                elif lk in _UPPER_ONE_KEYS and fval > 1.0:
                    findings.append(
                        _make_finding("STATS", "FAIL", "STATS.OUT_OF_RANGE", f"{loc}.{orig_k}", f"{orig_k}={fval} > 1.0")
                    )
                if lk in _NONNEG_KEYS and fval < 0.0:
                    findings.append(
                        _make_finding("STATS", "FAIL", "STATS.NEGATIVE_SCALE", f"{loc}.{orig_k}", f"{orig_k}={fval} < 0")
                    )
                if lk in _COUNT_KEYS and declared_n is not None and fval > declared_n:
                    findings.append(
                        _make_finding(
                            "STATS",
                            "FAIL",
                            "STATS.SAMPLE_SIZE_MISMATCH",
                            f"{loc}.{orig_k}",
                            f"reported {orig_k}={int(fval)} exceeds dataset N={declared_n}",
                        )
                    )

            ci_low = _parse_float(d.get(lower_keys.get("ci_low", "") or lower_keys.get("ci_lower", "")))
            ci_high = _parse_float(d.get(lower_keys.get("ci_high", "") or lower_keys.get("ci_upper", "")))
            if ci_low is not None or ci_high is not None:
                src_hits += 1
                has_uncertainty_note = True
            if any(
                k in lower_keys and d[lower_keys[k]] not in (None, False, "", "none")
                for k in ("sd", "std", "se", "sem", "ci", "effect_size", "cohens_d")
            ):
                has_uncertainty_note = True
            if any(
                k in lower_keys and str(d[lower_keys[k]]).strip().lower() not in {"", "false", "0", "none", "null"}
                for k in ("correction", "multiplicity", "adjusted")
            ):
                has_mult_adj = True

            if ci_low is not None and ci_high is not None:
                est = None
                for ek in ("estimate", "mean", "point", "value", "effect", "auc", "score", "accuracy", "r2", "effect_size"):
                    if ek in lower_keys:
                        est = _parse_float(d[lower_keys[ek]])
                        if est is not None:
                            break
                if ci_low > ci_high or (est is not None and (est < ci_low or est > ci_high)):
                    findings.append(
                        _make_finding(
                            "STATS",
                            "FAIL",
                            "STATS.CI_BOUNDS",
                            loc,
                            f"invalid CI [{ci_low}, {ci_high}]" + (f" around {est}" if est is not None else ""),
                        )
                    )
        if is_file_source and src_hits == 0:
            findings.append(_make_finding("STATS", "WARN", "STATS.EMPTY_METRICS", src_label, "no recognizable numeric metrics found"))
        metric_hits += src_hits

    if pvals_found > 0 and not has_uncertainty_note:
        findings.append(
            _make_finding(
                "STATS",
                "WARN",
                "STATS.MISSING_UNCERTAINTY",
                sources[0][0],
                "p-value reported without CI, SE/SD, or effect size",
            )
        )
    if pvals_found >= 2 and not has_mult_adj:
        findings.append(
            _make_finding(
                "STATS",
                "WARN",
                "STATS.UNADJUSTED_MULTIPLICITY",
                sources[0][0],
                f"{pvals_found} p-values with no multiplicity adjustment field",
            )
        )

    if not findings and metric_hits == 0 and not result_files:
        return "SKIP", "no result files or experiment metrics found", findings, flat_metrics, by_source_metrics, seen

    status = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else ("WARN" if findings else "PASS")
    summary = findings[0]["message"] if findings else f"{len(result_files)} result file(s) verified ({metric_hits} metric checks)"
    return status, summary, findings, flat_metrics, by_source_metrics, seen


def _check_input_mtime(root: Path, raw_inputs: Any, fallback_mtime: float | None) -> float | None:
    if isinstance(raw_inputs, list) and raw_inputs:
        mtimes: list[float] = []
        for item in raw_inputs:
            rel = item.get("path") if isinstance(item, dict) else item
            if not isinstance(rel, str):
                continue
            safe_p, err = _safe_under_root(rel, root)
            if not err and safe_p and safe_p.is_file():
                mtimes.append(safe_p.stat().st_mtime)
        if mtimes:
            return max(mtimes)
    return fallback_mtime


def _verify_receipt_artifact(
    root: Path,
    rel_rf: str,
    raw_path: Any,
    expected_sha: Any,
    *,
    is_output: bool,
    findings: list[dict[str, str]],
) -> Path | None:
    """Validate one receipt file path (existence as regular file, non-empty, optional sha256)."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        findings.append(
            _make_finding(
                "RUNS",
                "FAIL",
                "RUNS.CORRUPT_RECEIPT",
                rel_rf,
                f"receipt {'output' if is_output else 'input'} entry missing non-empty path",
            )
        )
        return None
    rel = raw_path.strip()
    safe_p, err = _safe_under_root(rel, root)
    if err or safe_p is None:
        findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", rel, err or "unsafe path"))
        return None
    missing_code = "RUNS.MISSING_OUTPUT" if is_output else "RUNS.MISSING_INPUT"
    mismatch_code = "RUNS.DIGEST_MISMATCH" if is_output else "RUNS.INPUT_DIGEST_MISMATCH"
    unhashed_code = "RUNS.UNHASHED_OUTPUT" if is_output else "RUNS.UNHASHED_INPUT"
    role = "output" if is_output else "input"
    if not safe_p.is_file() or safe_p.stat().st_size == 0:
        findings.append(
            _make_finding("RUNS", "FAIL", missing_code, rel, f"receipt {rel_rf} {role} missing or empty")
        )
        return None
    if isinstance(expected_sha, str) and expected_sha.strip():
        actual_sha = hashlib.sha256(safe_p.read_bytes()).hexdigest()
        if actual_sha != expected_sha.strip().lower():
            findings.append(
                _make_finding(
                    "RUNS",
                    "FAIL",
                    mismatch_code,
                    rel,
                    f"{role} SHA-256 changed since receipt {rel_rf} was recorded",
                )
            )
    else:
        findings.append(
            _make_finding(
                "RUNS",
                "WARN",
                unhashed_code,
                rel,
                f"receipt {rel_rf} {role} lacks sha256 digest",
            )
        )
    return safe_p


def _check_runs_gate(
    root: Path,
    exp_matrix: dict[str, Any],
    claims_entries: list[tuple[str, dict[str, Any]]],
    run_files: list[Path],
    data_ctx: dict[str, Any],
    initial_findings: list[dict[str, str]],
) -> tuple[str, str, list[dict[str, str]]]:
    findings: list[dict[str, str]] = list(initial_findings)
    experiments = exp_matrix.get("experiments") if isinstance(exp_matrix.get("experiments"), list) else []
    fallback_data_mtime = max((d["mtime"] for d in data_ctx.get("datasets", [])), default=None)
    checked = 0

    for exp in experiments:
        if not isinstance(exp, dict):
            continue
        eid = str(exp.get("id") or exp.get("name") or "exp")
        status_str = str(exp.get("status") or "").strip().lower()
        if status_str not in _COMPLETE_STATUSES:
            continue
        checked += 1
        out_items: list[str] = []
        for key in ("output_path", "result_path", "metrics_path"):
            if exp.get(key):
                out_items.append(str(exp[key]))
        if isinstance(exp.get("outputs"), list):
            out_items.extend(str(x) for x in exp["outputs"] if x)
        if not out_items:
            findings.append(_make_finding("RUNS", "WARN", "RUNS.NO_DECLARED_OUTPUT", f".research/experiment_matrix.yml:{eid}", f"{eid} marked complete without output paths"))
        input_mtime = _check_input_mtime(root, exp.get("inputs"), fallback_data_mtime)
        for item in out_items:
            safe_p, err = _safe_under_root(item, root)
            if err or safe_p is None:
                findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", item, err or "unsafe path"))
            elif not safe_p.is_file() or safe_p.stat().st_size == 0:
                findings.append(_make_finding("RUNS", "FAIL", "RUNS.MISSING_OUTPUT", item, f"{eid} output missing or 0 bytes"))
            elif input_mtime and safe_p.stat().st_mtime + 2.0 < input_mtime:
                findings.append(_make_finding("RUNS", "WARN", "RUNS.STALE_OUTPUT", item, f"{eid} output older than input dataset"))
        if "seed" not in exp and "random_seed" not in exp:
            findings.append(_make_finding("RUNS", "WARN", "RUNS.MISSING_SEED", f".research/experiment_matrix.yml:{eid}", f"{eid} missing `seed` provenance"))

    for cl_src, claims_data in claims_entries:
        claims = claims_data.get("claims") if isinstance(claims_data.get("claims"), list) else []
        for cl in claims:
            if not isinstance(cl, dict):
                continue
            cid = str(cl.get("id") or "claim")
            ev_type = str(cl.get("evidence_type") or "").strip()
            c_status = str(cl.get("status") or "").strip()
            ev_arts = cl.get("evidence_artifacts") if isinstance(cl.get("evidence_artifacts"), list) else []
            if c_status == "supported" and ev_type in {"dataset_output", "run_receipt"}:
                checked += 1
                art_paths = [
                    str(art.get("path") if isinstance(art, dict) else art)
                    for art in ev_arts
                    if (art.get("path") if isinstance(art, dict) else art)
                ]
                if not art_paths:
                    findings.append(
                        _make_finding("RUNS", "FAIL", "RUNS.MISSING_OUTPUT", f"{cl_src}:{cid}", f"supported empirical claim {cid} has no evidence_artifacts")
                    )
                    continue
                for art_path in art_paths:
                    safe_p, err = _safe_under_root(art_path, root)
                    if err or safe_p is None:
                        findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", f"{cid}:{art_path}", err or "unsafe path"))
                    elif not safe_p.is_file() or safe_p.stat().st_size == 0:
                        findings.append(_make_finding("RUNS", "FAIL", "RUNS.MISSING_OUTPUT", art_path, f"claim {cid} artifact missing or empty"))

    for rf in run_files:
        checked += 1
        rel_rf = _rel_display(rf, root)
        if _is_linked_or_escaped(rf, root):
            findings.append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", rel_rf, "run receipt path escapes workspace or traverses symlink/junction"))
            continue
        try:
            receipt = json.loads(rf.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            findings.append(_make_finding("RUNS", "FAIL", "RUNS.CORRUPT_RECEIPT", rel_rf, str(exc)))
            continue
        if not isinstance(receipt, dict) or not receipt or not any(
            k in receipt for k in ("run_id", "execution", "inputs", "outputs")
        ):
            findings.append(
                _make_finding(
                    "RUNS",
                    "FAIL",
                    "RUNS.CORRUPT_RECEIPT",
                    rel_rf,
                    "run receipt JSON must be an object with provenance fields",
                )
            )
            continue

        execution = receipt.get("execution")
        if "execution" in receipt and (not isinstance(execution, dict) or "status" not in execution):
            findings.append(
                _make_finding(
                    "RUNS",
                    "FAIL",
                    "RUNS.CORRUPT_RECEIPT",
                    rel_rf,
                    "receipt `execution` must be an object containing `status`",
                )
            )
            continue

        incomplete_fields: list[str] = []
        if isinstance(execution, dict) and "status" in execution:
            ex_st = execution.get("status")
            ex_norm = (ex_st if isinstance(ex_st, str) else ("" if ex_st is None else str(ex_st))).strip().lower()
            if ex_norm not in _COMPLETE_STATUSES:
                incomplete_fields.append(f"execution.status={ex_st!r}")
        if "status" in receipt:
            top_st = receipt.get("status")
            top_norm = (top_st if isinstance(top_st, str) else ("" if top_st is None else str(top_st))).strip().lower()
            if top_norm not in _COMPLETE_STATUSES:
                incomplete_fields.append(f"status={top_st!r}")
        if incomplete_fields:
            findings.append(
                _make_finding(
                    "RUNS",
                    "FAIL",
                    "RUNS.INCOMPLETE_RUN",
                    rel_rf,
                    f"run receipt has non-complete status ({', '.join(incomplete_fields)})",
                )
            )

        if "inputs" in receipt and not isinstance(receipt.get("inputs"), list):
            findings.append(_make_finding("RUNS", "FAIL", "RUNS.CORRUPT_RECEIPT", rel_rf, "receipt `inputs` must be a list"))
            continue
        outputs = receipt.get("outputs")
        if outputs is not None and not isinstance(outputs, list):
            findings.append(_make_finding("RUNS", "FAIL", "RUNS.CORRUPT_RECEIPT", rel_rf, "receipt `outputs` must be a list"))
            continue
        design_rev = receipt.get("design_revision")
        if "design_revision" in receipt and design_rev is not None and not isinstance(design_rev, dict):
            findings.append(_make_finding("RUNS", "FAIL", "RUNS.CORRUPT_RECEIPT", rel_rf, "receipt `design_revision` must be an object"))
            continue

        for inp in receipt.get("inputs") or []:
            if isinstance(inp, str):
                _verify_receipt_artifact(root, rel_rf, inp, None, is_output=False, findings=findings)
            elif isinstance(inp, dict):
                _verify_receipt_artifact(
                    root, rel_rf, inp.get("path"), inp.get("sha256"), is_output=False, findings=findings
                )
            else:
                findings.append(
                    _make_finding("RUNS", "FAIL", "RUNS.CORRUPT_RECEIPT", rel_rf, "receipt input entry must be a string or object")
                )

        if isinstance(execution, dict) and execution.get("script_path") is not None:
            _verify_receipt_artifact(
                root,
                rel_rf,
                execution.get("script_path"),
                execution.get("script_sha256"),
                is_output=False,
                findings=findings,
            )
        if isinstance(design_rev, dict) and design_rev.get("brief_path") is not None:
            _verify_receipt_artifact(
                root,
                rel_rf,
                design_rev.get("brief_path"),
                design_rev.get("brief_sha256"),
                is_output=False,
                findings=findings,
            )

        if not outputs:
            findings.append(
                _make_finding(
                    "RUNS",
                    "WARN",
                    "RUNS.NO_DECLARED_OUTPUT",
                    rel_rf,
                    f"receipt {rel_rf} declares no outputs",
                )
            )
            continue

        rec_input_mtime = _check_input_mtime(root, receipt.get("inputs"), fallback_data_mtime)
        for out in outputs:
            if isinstance(out, str):
                out_path, expected_sha = out, None
            elif isinstance(out, dict):
                out_path, expected_sha = out.get("path"), out.get("sha256")
            else:
                findings.append(
                    _make_finding("RUNS", "FAIL", "RUNS.CORRUPT_RECEIPT", rel_rf, "receipt output entry must be a string or object")
                )
                continue
            safe_p = _verify_receipt_artifact(
                root, rel_rf, out_path, expected_sha, is_output=True, findings=findings
            )
            if safe_p is not None and rec_input_mtime and safe_p.stat().st_mtime + 2.0 < rec_input_mtime:
                findings.append(
                    _make_finding(
                        "RUNS",
                        "WARN",
                        "RUNS.STALE_OUTPUT",
                        str(out_path).strip(),
                        f"receipt {rel_rf} output older than input",
                    )
                )

    if checked == 0 and not findings:
        return "SKIP", "no completed runs, receipts, or supported empirical claims found", findings

    status = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else ("WARN" if findings else "PASS")
    summary = findings[0]["message"] if findings else f"{checked} run/claim provenance record(s) verified"
    return status, summary, findings


def _check_figures_gate(
    root: Path,
    figures_entries: list[tuple[str, dict[str, Any]]],
    claims_entries: list[tuple[str, dict[str, Any]]],
    flat_metrics: dict[str, list[float]],
    by_source_metrics: dict[str, dict[str, list[float]]],
    initial_findings: list[dict[str, str]],
) -> tuple[str, str, list[dict[str, str]]]:
    findings: list[dict[str, str]] = list(initial_findings)
    claim_ids_by_scope: dict[str, set[str]] = {}
    for csrc, cdata in claims_entries:
        scope_key = str(Path(csrc).parent.parent).replace("\\", "/")
        claim_ids_by_scope[scope_key] = {
            str(c.get("id"))
            for c in (cdata.get("claims") if isinstance(cdata.get("claims"), list) else [])
            if isinstance(c, dict) and c.get("id")
        }

    all_entries: list[tuple[str, Any]] = []
    for fsrc, fdata in figures_entries:
        for group_key in ("figures", "tables"):
            grp = fdata.get(group_key)
            if grp is not None and not isinstance(grp, list):
                findings.append(_make_finding("FIGURES", "FAIL", "FIGURES.INVALID_SCHEMA", fsrc, f"`{group_key}` must be a list"))
                continue
            for item in grp or []:
                all_entries.append((fsrc, item))

    if not all_entries and not findings:
        fig_dir = root / "figures"
        if fig_dir.is_dir() and not _is_linked_or_escaped(fig_dir, root):
            raw_files = [p for p in sorted(fig_dir.iterdir()) if p.is_file()]
            if raw_files:
                findings.append(
                    _make_finding("FIGURES", "WARN", "FIGURES.UNINDEXED_ASSETS", "figures/", f"{len(raw_files)} asset(s) present without .paper/figures.yml index")
                )
                return "WARN", findings[0]["message"], findings
        return "SKIP", "no .paper/figures.yml or figures/ assets found", findings

    seen_ids_by_scope: dict[str, set[str]] = defaultdict(set)
    verified_entries = 0
    for fsrc, fig in all_entries:
        if not isinstance(fig, dict):
            findings.append(_make_finding("FIGURES", "FAIL", "FIGURES.INVALID_ENTRY", fsrc, "figure/table entry must be a mapping"))
            continue
        fscope = str(Path(fsrc).parent.parent).replace("\\", "/")
        fid = str(fig.get("id") or "fig")
        if fid in seen_ids_by_scope[fscope]:
            findings.append(_make_finding("FIGURES", "FAIL", "FIGURES.DUPLICATE_ID", f"{fsrc}:{fid}", f"duplicate figure/table id {fid!r}"))
        seen_ids_by_scope[fscope].add(fid)

        fpath = fig.get("file") or fig.get("path")
        checked_something = False
        if fpath:
            f_str = str(fpath).strip()
            check_target = str(fig.get("document_path") or "") if f_str in _EMBEDDED_FIGURE_SENTINELS else f_str
            if check_target:
                checked_something = True
                safe_p, err = _safe_under_root(check_target, root)
                if err or safe_p is None:
                    findings.append(_make_finding("FIGURES", "FAIL", "FIGURES.PATH_ESCAPE", f"{fid}:{check_target}", err or "unsafe path"))
                elif not safe_p.is_file() or safe_p.stat().st_size == 0:
                    findings.append(_make_finding("FIGURES", "FAIL", "FIGURES.MISSING_ASSET", check_target, f"asset {fid} missing or 0 bytes"))
            elif f_str in _EMBEDDED_FIGURE_SENTINELS:
                findings.append(_make_finding("FIGURES", "WARN", "FIGURES.MISSING_ASSET", f"{fsrc}:{fid}", f"embedded asset {fid} missing document_path"))

        supports = fig.get("supports_claims")
        if isinstance(supports, list) and supports:
            scoped_claim_ids = claim_ids_by_scope.get(fscope, set())
            for cid in supports:
                checked_something = True
                if str(cid) not in scoped_claim_ids:
                    findings.append(
                        _make_finding("FIGURES", "FAIL", "FIGURES.ORPHAN_CLAIM_LINK", f"{fsrc}:{fid}", f"supports unknown claim {cid!r}")
                    )

        kn_raw = fig.get("key_numbers")
        kn_texts = [str(x) for x in kn_raw] if isinstance(kn_raw, list) else ([str(kn_raw)] if kn_raw is not None else [])
        src_ref = str(fig.get("source_artifact") or fig.get("source") or "").replace("\\", "/").lstrip("./")
        metric_pool = by_source_metrics.get(src_ref, flat_metrics) if (src_ref and src_ref in by_source_metrics) else flat_metrics

        for kn in kn_texts:
            for m in _KEY_VAL_PAIR_RE.finditer(kn):
                metric_key = m.group(1).lower()
                fig_val = _parse_float(m.group(2))
                if fig_val is not None and metric_key in metric_pool and metric_pool[metric_key]:
                    checked_something = True
                    candidates = metric_pool[metric_key]
                    if not any(abs(fig_val - rv) <= max(1e-9, abs(rv) * 1e-3) for rv in candidates):
                        findings.append(
                            _make_finding(
                                "FIGURES",
                                "FAIL",
                                "FIGURES.NUMBER_MISMATCH",
                                f"{fsrc}:{fid}",
                                f"{metric_key}={fig_val} disagrees with recorded result value(s) {candidates}",
                            )
                        )
        if not checked_something and not kn_texts:
            findings.append(_make_finding("FIGURES", "WARN", "FIGURES.MISSING_ASSET", f"{fsrc}:{fid}", f"entry {fid} has no file, document_path, or key_numbers"))
        else:
            verified_entries += 1

    status = "FAIL" if any(f["severity"] == "FAIL" for f in findings) else ("WARN" if findings else "PASS")
    summary = findings[0]["message"] if findings else f"{verified_entries} figure/table asset(s) verified"
    return status, summary, findings


def _collect_protected_write_targets(
    root: Path,
    *,
    data_dict: dict[str, Any],
    exp_matrix: dict[str, Any],
    claims_entries: list[tuple[str, dict[str, Any]]],
    figures_entries: list[tuple[str, dict[str, Any]]],
    run_files: list[Path],
    selected_data_paths: set[Path],
    selected_result_paths: set[Path],
) -> tuple[set[str], set[tuple[str, ...]], list[re.Pattern[str]]]:
    """Collect normalized protected file paths, directory prefixes, and glob regexes across the workspace inventory."""
    protected_norm_files: set[str] = set()
    protected_dir_rel_parts: set[tuple[str, ...]] = set()
    protected_glob_regexes: list[re.Pattern[str]] = []
    reserved_roots = {root, root / ".research"}

    def _add_norm_file(path: Path) -> None:
        try:
            protected_norm_files.add(os.path.normcase(str(path.resolve())))
        except OSError:
            pass

    def _add_protected_dir(dir_path: Path) -> None:
        if dir_path in reserved_roots:
            return
        try:
            rel_parts = tuple(os.path.normcase(part) for part in dir_path.relative_to(root).parts)
            if rel_parts:
                protected_dir_rel_parts.add(rel_parts)
        except ValueError:
            pass

    def _walk_safe_dir(base_dir: Path) -> None:
        if not base_dir.is_dir() or _is_linked_or_escaped(base_dir, root):
            return
        for dirpath, dirnames, filenames in os.walk(base_dir, followlinks=False):
            cur_dir = Path(dirpath)
            dirnames[:] = [d for d in dirnames if not _is_linked_or_escaped(cur_dir / d, root)]
            for fname in filenames:
                fpath = cur_dir / fname
                if not _is_linked_or_escaped(fpath, root):
                    _add_norm_file(fpath)

    def _register_glob_matches(glob_pat: str) -> None:
        for match in glob.glob(glob_pat, recursive=True):
            safe_m, err = _safe_under_root(match, root)
            if not err and safe_m is not None:
                if safe_m.is_dir():
                    _add_protected_dir(safe_m)
                    _walk_safe_dir(safe_m)
                else:
                    _add_norm_file(safe_m)

    def _register_command_candidate(
        cand: str, *, existing_only: bool = False, explicit_path: bool = False
    ) -> None:
        cleaned = cand.strip().replace("\\", "/")
        if not cleaned or cleaned.lower() in _COMMAND_INTERPRETERS or _REMOTE_URL_RE.match(cleaned):
            return
        if cleaned.startswith("-"):
            tok_p, tok_err = _safe_under_root(cleaned, root)
            if not tok_err and tok_p is not None and tok_p.is_file():
                _add_norm_file(tok_p)
            return
        cmd_dir_hint = cleaned.endswith("/")
        has_star_q = "*" in cleaned or "?" in cleaned
        has_glob_meta = has_star_q or ("[" in cleaned and "]" in cleaned)
        tok_p: Path | None = None
        tok_err: str | None = "wildcard path"
        if not has_star_q:
            tok_p, tok_err = _safe_under_root(cleaned, root)
            if not tok_err and tok_p is not None and tok_p not in reserved_roots:
                if tok_p.is_dir() or (not existing_only and cmd_dir_hint):
                    _add_protected_dir(tok_p)
                    _walk_safe_dir(tok_p)
                elif tok_p.is_file() or (
                    not existing_only and (explicit_path or tok_p.suffix.lower() in _PROTECTED_CMD_SUFFIXES)
                ):
                    _add_norm_file(tok_p)
        if not existing_only and has_glob_meta and not (not has_star_q and not tok_err and tok_p is not None and tok_p.exists()):
            protected_glob_regexes.extend(_compile_workspace_glob_regexes(cleaned, root))
            glob_pat = cleaned if Path(cleaned).is_absolute() else str(root / cleaned)
            _register_glob_matches(glob_pat)
            if "[" in cleaned and has_star_q:
                escaped_pat = "".join("[[]" if ch == "[" else ch for ch in glob_pat)
                _register_glob_matches(escaped_pat)

    def _register_path_str(raw: str, *, allow_command_tokens: bool = False) -> None:
        s = raw.strip().replace("\\", "/")
        if not s or s in _EMBEDDED_FIGURE_SENTINELS or _REMOTE_URL_RE.match(s):
            return
        declared_dir_hint = s.endswith("/")
        has_star_q = ("*" in s or "?" in s)
        has_glob_meta = has_star_q or ("[" in s and "]" in s)
        safe_p: Path | None = None
        err: str | None = "wildcard path"
        if not has_star_q:
            safe_p, err = _safe_under_root(s, root)
            if not err and safe_p is not None:
                if safe_p.is_dir() or declared_dir_hint:
                    _add_protected_dir(safe_p)
                    _walk_safe_dir(safe_p)
                else:
                    _add_norm_file(safe_p)
        is_raw_cmd_line = allow_command_tokens and _looks_like_shell_command_line(s, root=root)
        if (
            has_glob_meta
            and not is_raw_cmd_line
            and not (not has_star_q and not err and safe_p is not None and safe_p.exists())
        ):
            protected_glob_regexes.extend(_compile_workspace_glob_regexes(s, root))
            glob_pat = s if Path(s).is_absolute() else str(root / s)
            _register_glob_matches(glob_pat)
            if "[" in s and has_star_q:
                escaped_pat = "".join("[[]" if ch == "[" else ch for ch in glob_pat)
                _register_glob_matches(escaped_pat)
        if allow_command_tokens and (has_star_q or err or safe_p is None or not safe_p.exists()):
            for cand, existing_only, explicit_path in _extract_command_candidates_ex(raw, root=root):
                _register_command_candidate(
                    cand, existing_only=existing_only, explicit_path=explicit_path
                )

    def _register_any(
        val: Any,
        *,
        dict_keys: tuple[str, ...],
        cmd_keys: tuple[str, ...] = (),
        nested_keys: tuple[str, ...] = (),
        allow_command_tokens: bool = False,
    ) -> None:
        if isinstance(val, Path):
            _register_path_str(str(val), allow_command_tokens=allow_command_tokens)
        elif isinstance(val, str):
            _register_path_str(val, allow_command_tokens=allow_command_tokens)
        elif isinstance(val, (list, tuple, set)):
            if allow_command_tokens and isinstance(val, (list, tuple)) and all(isinstance(x, (str, Path)) for x in val):
                strs = [str(x).strip() for x in val if str(x).strip()]
                if strs:
                    first_s = strs[0]
                    is_argv_vec = (
                        _is_interpreter_token(first_s)
                        and not all(_looks_like_shell_command_line(s, root=root) for s in strs)
                    ) or (len(strs) >= 2 and not any(_looks_like_shell_command_line(s, root=root) for s in strs)) or (
                        len(strs) == 1 and bool(_WHOLE_FLAG_ASSIGN_RE.match(first_s))
                    )
                    if is_argv_vec:
                        for cand, existing_only, explicit_path in _extract_structured_argv_candidates_ex(
                            strs, root=root
                        ):
                            _register_command_candidate(
                                cand, existing_only=existing_only, explicit_path=explicit_path
                            )
                        return
            for item in val:
                _register_any(
                    item,
                    dict_keys=dict_keys,
                    cmd_keys=cmd_keys,
                    nested_keys=nested_keys,
                    allow_command_tokens=allow_command_tokens,
                )
        elif isinstance(val, dict):
            for key in dict_keys:
                if key in val and val[key] is not None:
                    _register_any(
                        val[key],
                        dict_keys=dict_keys,
                        cmd_keys=cmd_keys,
                        nested_keys=nested_keys,
                        allow_command_tokens=False,
                    )
            for key in cmd_keys:
                if key in val and val[key] is not None:
                    _register_any(
                        val[key],
                        dict_keys=dict_keys,
                        cmd_keys=cmd_keys,
                        nested_keys=nested_keys,
                        allow_command_tokens=True,
                    )
            for key in nested_keys:
                if key in val and val[key] is not None:
                    _register_any(
                        val[key],
                        dict_keys=dict_keys,
                        cmd_keys=cmd_keys,
                        nested_keys=nested_keys,
                        allow_command_tokens=False,
                    )

    # 1. Selected CLI paths and discovered run receipt files
    for p in selected_data_paths | selected_result_paths | set(run_files):
        if not _is_linked_or_escaped(p, root):
            _add_norm_file(p)

    # 2. Default data/ and results/ trees (plus project-scoped data/ and results/)
    _walk_safe_dir(root / "data")
    _walk_safe_dir(root / "results")

    data_dicts: list[dict[str, Any]] = [data_dict]
    exp_matrices: list[dict[str, Any]] = [exp_matrix]
    manifest_docs: list[dict[str, Any]] = []

    def _safe_load_yaml_doc(cand: Path) -> dict[str, Any] | None:
        if _is_linked_or_escaped(cand, root) or not cand.is_file():
            return None
        loaded, err = _load_yaml_checked(cand)
        return loaded if not err and isinstance(loaded, dict) else None

    root_manifest = _safe_load_yaml_doc(root / ".research" / "project_manifest.yml")
    if root_manifest is not None:
        manifest_docs.append(root_manifest)

    projects_root = root / ".research" / "projects"
    if projects_root.is_dir() and not _is_linked_or_escaped(projects_root, root):
        for pdir in sorted(projects_root.iterdir()):
            if not pdir.is_dir() or _is_linked_or_escaped(pdir, root):
                continue
            _walk_safe_dir(pdir / "data")
            _walk_safe_dir(pdir / "results")
            p_dd = _safe_load_yaml_doc(pdir / "data_dictionary.yml")
            if p_dd is not None:
                data_dicts.append(p_dd)
            p_em = _safe_load_yaml_doc(pdir / "experiment_matrix.yml")
            if p_em is not None:
                exp_matrices.append(p_em)
            p_pm = _safe_load_yaml_doc(pdir / "project_manifest.yml")
            if p_pm is not None:
                manifest_docs.append(p_pm)

    # 3. Declared datasets from all data_dictionary.yml files (independent of --data)
    dd_keys = ("path", "location", "file", "data_path", "dataset_path")
    for dd in data_dicts:
        for section_key in ("datasets", "files", "sources", "tables"):
            sec = dd.get(section_key)
            if isinstance(sec, list):
                _register_any(sec, dict_keys=dd_keys, nested_keys=("files", "paths"))
            elif isinstance(sec, dict):
                for entry in sec.values():
                    _register_any(entry, dict_keys=dd_keys, nested_keys=("files", "paths"))

    # 4. Declared experiment inputs, outputs, scripts, entrypoints (regardless of status / --results)
    em_keys = (
        "path", "location", "file", "output_path", "result_path", "metrics_path",
        "script_path", "script", "config_path", "log_path", "data_path", "dataset_path",
    )
    for em in exp_matrices:
        for exp in em.get("experiments", []) if isinstance(em.get("experiments"), list) else []:
            if isinstance(exp, dict):
                _register_any(
                    exp,
                    dict_keys=em_keys,
                    cmd_keys=("entrypoint", "command", "command_or_procedure", "argv"),
                    nested_keys=("inputs", "outputs", "artifacts"),
                )

    # 5. Declared project_manifest.yml datasets, data_sources, entrypoints, important_outputs, deliverable
    pm_cmd_keys = ("entrypoint", "command", "command_or_procedure", "argv")
    for pm in manifest_docs:
        for pm_key in ("datasets", "data_sources", "important_outputs", "paper_or_deliverable"):
            pm_val = pm.get(pm_key)
            if isinstance(pm_val, dict):
                for entry in pm_val.values():
                    _register_any(entry, dict_keys=("path", "location", "file", "data_path", "dataset_path"))
            else:
                _register_any(pm_val, dict_keys=("path", "location", "file", "data_path", "dataset_path"))
        for ep_key in ("entrypoints", "main_entrypoints"):
            ep_val = pm.get(ep_key)
            if isinstance(ep_val, dict):
                for entry in ep_val.values():
                    _register_any(
                        entry,
                        dict_keys=("path", "script_path", "script", "file"),
                        cmd_keys=pm_cmd_keys,
                        allow_command_tokens=True,
                    )
            else:
                _register_any(
                    ep_val,
                    dict_keys=("path", "script_path", "script", "file"),
                    cmd_keys=pm_cmd_keys,
                    allow_command_tokens=True,
                )

    # 6. Run receipt artifacts across all run_files (regardless of status or file extension)
    for rf in run_files:
        if _is_linked_or_escaped(rf, root):
            continue
        try:
            receipt = json.loads(rf.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(receipt, dict):
            continue
        for rec_key in ("inputs", "outputs", "artifacts"):
            _register_any(receipt.get(rec_key), dict_keys=("path", "location", "file"))
        execution = receipt.get("execution")
        if isinstance(execution, dict):
            _register_any(
                execution,
                dict_keys=("script_path", "script", "config_path", "log_path"),
                cmd_keys=pm_cmd_keys,
            )
        design_rev = receipt.get("design_revision")
        if isinstance(design_rev, dict):
            _register_any(design_rev.get("brief_path"), dict_keys=("path",))

    # 7. Claim evidence artifacts (regardless of claim status or evidence_type) and figure assets
    for _csrc, cdata in claims_entries:
        for cl in cdata.get("claims") if isinstance(cdata.get("claims"), list) else []:
            if isinstance(cl, dict):
                _register_any(cl.get("evidence_artifacts"), dict_keys=("path", "file", "location"))
    for _fsrc, fdata in figures_entries:
        for grp_key in ("figures", "tables"):
            for fig in fdata.get(grp_key) if isinstance(fdata.get(grp_key), list) else []:
                if isinstance(fig, dict):
                    for fig_key in ("file", "path", "document_path", "source_artifact", "source"):
                        if fig.get(fig_key) is not None:
                            _register_any(fig.get(fig_key), dict_keys=("path", "file"))

    return protected_norm_files, protected_dir_rel_parts, protected_glob_regexes


def verify_analysis(
    project_root: Path,
    *,
    data_paths: list[Path] | None = None,
    result_paths: list[Path] | None = None,
    strict: bool = False,
    write_report: Path | None = None,
) -> dict[str, Any]:
    """Run all 4 deterministic Stage 4-6 empirical verification gates on a project."""
    raw_root = Path(project_root).expanduser()
    if _is_linked_or_escaped(raw_root, raw_root) or not raw_root.exists() or not raw_root.is_dir():
        return {
            "schema_version": TOOL_VERSION,
            "ok": False,
            "verdict": "FAIL",
            "project_root": str(project_root),
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "counts": {"fail": 1, "warn": 0, "skip": 3, "pass": 0},
            "gates": {g: {"status": "FAIL" if g == "DATA" else "SKIP", "summary": "invalid project root"} for g in ("DATA", "STATS", "RUNS", "FIGURES")},
            "findings": [_make_finding("DATA", "FAIL", "DATA.INVALID_ROOT", str(project_root), "project root missing or unsafe")],
        }
    root = raw_root.resolve()

    gate_init: dict[str, list[dict[str, str]]] = defaultdict(list)

    def _safe_load(rel: Path, gate: str, code_esc: str, code_yaml: str) -> dict[str, Any] | None:
        cand = root / rel
        if _is_linked_or_escaped(cand, root):
            gate_init[gate].append(_make_finding(gate, "FAIL", code_esc, str(rel).replace("\\", "/"), "metadata path traverses symlink/junction"))
            return None
        if not cand.exists():
            return None
        loaded, err = _load_yaml_checked(cand)
        if err:
            gate_init[gate].append(_make_finding(gate, "FAIL", code_yaml, str(rel).replace("\\", "/"), err))
            return None
        return loaded or {}

    data_dict = _safe_load(Path(".research") / "data_dictionary.yml", "DATA", "DATA.PATH_ESCAPE", "DATA.INVALID_YAML") or {}
    exp_matrix = _safe_load(Path(".research") / "experiment_matrix.yml", "RUNS", "RUNS.PATH_ESCAPE", "RUNS.INVALID_YAML") or {}

    claims_entries: list[tuple[str, dict[str, Any]]] = []
    figures_entries: list[tuple[str, dict[str, Any]]] = []
    run_files: list[Path] = []

    def _scan_meta_scope(prefix: Path) -> None:
        cl = _safe_load(prefix / ".paper" / "claims.yml", "RUNS", "RUNS.PATH_ESCAPE", "RUNS.INVALID_YAML")
        if cl is not None:
            claims_entries.append((str((prefix / ".paper" / "claims.yml")).replace("\\", "/"), cl))
        fg = _safe_load(prefix / ".paper" / "figures.yml", "FIGURES", "FIGURES.PATH_ESCAPE", "FIGURES.INVALID_YAML")
        if fg is not None:
            figures_entries.append((str((prefix / ".paper" / "figures.yml")).replace("\\", "/"), fg))

    _scan_meta_scope(Path("."))
    root_runs_dir = root / ".research" / "runs"
    if root_runs_dir.is_dir():
        if _is_linked_or_escaped(root_runs_dir, root):
            gate_init["RUNS"].append(_make_finding("RUNS", "FAIL", "RUNS.PATH_ESCAPE", ".research/runs", "runs directory traverses symlink/junction"))
        else:
            run_files.extend(sorted(root_runs_dir.glob("*.json")))

    projects_root = root / ".research" / "projects"
    if projects_root.is_dir() and not _is_linked_or_escaped(projects_root, root):
        for pdir in sorted(projects_root.iterdir()):
            if pdir.is_dir() and not _is_linked_or_escaped(pdir, root):
                rel_p = pdir.relative_to(root)
                _scan_meta_scope(rel_p)
                pruns = pdir / "runs"
                if pruns.is_dir() and not _is_linked_or_escaped(pruns, root):
                    run_files.extend(sorted(pruns.glob("*.json")))

    d_stat, d_sum, d_find, d_ctx = _check_data_gate(root, data_dict, data_paths, gate_init["DATA"])
    s_stat, s_sum, s_find, flat_metrics, by_source_metrics, res_seen = _check_stats_gate(
        root, exp_matrix, data_dict, d_ctx, run_files, result_paths
    )
    r_stat, r_sum, r_find = _check_runs_gate(root, exp_matrix, claims_entries, run_files, d_ctx, gate_init["RUNS"])
    f_stat, f_sum, f_find = _check_figures_gate(
        root, figures_entries, claims_entries, flat_metrics, by_source_metrics, gate_init["FIGURES"]
    )

    findings = d_find + s_find + r_find + f_find
    fail_n = sum(1 for f in findings if f["severity"] == "FAIL")
    warn_n = sum(1 for f in findings if f["severity"] == "WARN")
    gates = {
        "DATA": {"status": d_stat, "summary": d_sum},
        "STATS": {"status": s_stat, "summary": s_sum},
        "RUNS": {"status": r_stat, "summary": r_sum},
        "FIGURES": {"status": f_stat, "summary": f_sum},
    }
    pass_n = sum(1 for g in gates.values() if g["status"] == "PASS")
    skip_n = sum(1 for g in gates.values() if g["status"] == "SKIP")
    if fail_n > 0:
        verdict = "FAIL"
    elif warn_n > 0:
        verdict = "WARN"
    elif pass_n == 0:
        verdict = "SKIP"
    else:
        verdict = "PASS"
    ok = (fail_n == 0) and (not strict or (warn_n == 0 and pass_n > 0))

    report: dict[str, Any] = {
        "schema_version": TOOL_VERSION,
        "ok": ok,
        "verdict": verdict,
        "project_root": str(root),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "counts": {"fail": fail_n, "warn": warn_n, "pass": pass_n, "skip": skip_n},
        "gates": gates,
        "findings": findings,
    }

    if write_report is not None:
        raw_write_str = str(write_report)
        write_report_path = Path(write_report)
        dest = write_report_path if write_report_path.is_absolute() else (root / write_report_path)
        protected_norm_paths, protected_dir_rel_parts, protected_glob_regexes = _collect_protected_write_targets(
            root,
            data_dict=data_dict,
            exp_matrix=exp_matrix,
            claims_entries=claims_entries,
            figures_entries=figures_entries,
            run_files=run_files,
            selected_data_paths=set(d_ctx.get("paths", set())),
            selected_result_paths=set(res_seen),
        )

        dest_is_dir = False
        dest_is_protected = False
        try:
            dest_resolved = dest.resolve()
            dest_is_dir = dest.is_dir() or raw_write_str.strip().endswith(("/", "\\"))
            if os.path.normcase(str(dest_resolved)) in protected_norm_paths:
                dest_is_protected = True
            else:
                rel_parts = tuple(os.path.normcase(part) for part in dest_resolved.relative_to(root).parts)
                if rel_parts:
                    rel_posix = os.path.normcase("/".join(dest_resolved.relative_to(root).parts)).replace("\\", "/")
                    if any(len(rel_parts) >= len(dp) and rel_parts[: len(dp)] == dp for dp in protected_dir_rel_parts):
                        dest_is_protected = True
                    elif any(rx.match(rel_posix) is not None for rx in protected_glob_regexes):
                        dest_is_protected = True
                    elif rel_parts[0] in {".paper", "figures", "data", "results"}:
                        dest_is_protected = True
                    elif len(rel_parts) >= 2 and rel_parts[0] == ".research" and rel_parts[1] == "runs":
                        dest_is_protected = True
                    elif (
                        len(rel_parts) == 2
                        and rel_parts[0] == ".research"
                        and rel_parts[1] in _PROTECTED_RESEARCH_METADATA
                    ):
                        dest_is_protected = True
                    elif len(rel_parts) >= 4 and rel_parts[0] == ".research" and rel_parts[1] == "projects":
                        if rel_parts[3] in {".paper", "runs", "figures", "data", "results"}:
                            dest_is_protected = True
                        elif len(rel_parts) == 4 and rel_parts[3] in _PROTECTED_RESEARCH_METADATA:
                            dest_is_protected = True
        except (OSError, ValueError):
            dest_is_protected = False

        if (
            _has_any_linked_ancestor(dest)
            or _is_linked_node(dest)
            or _is_linked_or_escaped(dest, root)
        ):
            report["write_error"] = "Refused unsafe or escaped write-report destination"
            report["ok"] = False
            report["verdict"] = "FAIL"
        elif dest_is_dir:
            report["write_error"] = "Refused directory as write-report destination"
            report["ok"] = False
            report["verdict"] = "FAIL"
        elif dest_is_protected:
            report["write_error"] = "Refused overwriting protected workspace metadata or audited artifact"
            report["ok"] = False
            report["verdict"] = "FAIL"
        else:
            tmp_p: str | None = None
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_p = tempfile.mkstemp(prefix=".analysis_audit.", suffix=".tmp", dir=str(dest.parent))
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                if _has_any_linked_ancestor(dest) or _is_linked_node(dest) or dest.is_dir():
                    raise OSError("Unsafe or directory report destination")
                os.replace(tmp_p, dest)
                report["report_path"] = str(dest)
            except OSError as exc:
                if tmp_p:
                    Path(tmp_p).unlink(missing_ok=True)
                report["write_error"] = f"Unable to write report: {type(exc).__name__}"
                report["ok"] = False
                report["verdict"] = "FAIL"

    return report


def format_human_report(report: dict[str, Any], *, max_findings: int = 8) -> str:
    """Format a compact <=20-line terminal summary for quick user scanning."""
    c = report["counts"]
    lines = [
        f"[check-analysis] VERDICT: {report['verdict']} ({c['fail']} fail, {c['warn']} warn) - root: {report['project_root']}",
        "GATE     STATUS  SUMMARY",
    ]
    for gate_name in ("DATA", "STATS", "RUNS", "FIGURES"):
        info = report["gates"][gate_name]
        lines.append(f"{gate_name:<8} {info['status']:<7} {info['summary'][:90]}")

    ordered = sorted(report["findings"], key=lambda x: (0 if x["severity"] == "FAIL" else 1, x["gate"], x["code"]))
    if ordered:
        lines.append("FINDINGS:")
        for item in ordered[:max_findings]:
            lines.append(f"  [{item['severity']}] {item['code']}  {item['target']} - {item['message']}")
        extra = len(ordered) - max_findings
        if extra > 0:
            lines.append(f"  ... +{extra} more finding(s); re-run with --json for full details.")

    if report.get("report_path"):
        lines.append(f"Report: {report['report_path']}")
    if report.get("write_error"):
        lines.append(f"[FAIL] {report['write_error']}")

    if c["fail"] or report["verdict"] == "FAIL":
        next_line = f"Next: fix {max(1, c['fail'])} FAIL item(s), then re-run `research-hub context check-analysis`."
    elif c["warn"]:
        next_line = "Next: review WARN item(s) or run with --strict."
    elif report["verdict"] == "SKIP":
        next_line = "Next: add data/, results/, or .research/ manifests, then re-run `research-hub context check-analysis`."
    else:
        next_line = "Next: ready for Stage 6-7 synthesis (`paper-memory-builder`)."
    lines.append(next_line)
    return "\n".join(lines[:20])


def _resolve_root(args: argparse.Namespace, cfg: Any) -> Path:
    explicit = getattr(args, "project", None) or getattr(args, "vault", None)
    if explicit:
        return Path(explicit).expanduser()
    if cfg is not None and getattr(cfg, "research_hub_dir", None):
        return Path(cfg.research_hub_dir).parent
    return Path.cwd()


def context_check_analysis(args: argparse.Namespace, cfg: Any) -> int:
    """CLI handler for `research-hub context check-analysis` and standalone `research-hub-check-analysis`."""
    raw_root = _resolve_root(args, cfg)
    data_list = [Path(p) for p in (getattr(args, "data", None) or [])]
    res_list = [Path(p) for p in (getattr(args, "results", None) or [])]
    raw_write = getattr(args, "write_report", None)
    write_trailing_dir = isinstance(raw_write, str) and raw_write.strip().endswith(("/", "\\"))
    write_p = None if write_trailing_dir else (Path(raw_write) if raw_write else None)
    want_json = bool(getattr(args, "json", False))

    if raw_root.exists() and raw_root.is_dir() and not _is_linked_or_escaped(raw_root, raw_root):
        res_root = raw_root.resolve()
        for p in data_list + res_list:
            safe_p, err = _safe_under_root(p, res_root)
            if err or safe_p is None:
                if want_json:
                    print(json.dumps({"ok": False, "verdict": "FAIL", "error": f"unsafe explicit path: {p} ({err})"}))
                else:
                    print(f"[check-analysis] ERROR: unsafe explicit path: {p} ({err})", file=sys.stderr)
                return 2
            if not safe_p.exists():
                if want_json:
                    print(json.dumps({"ok": False, "verdict": "FAIL", "error": f"explicit path does not exist: {p}"}))
                else:
                    print(f"[check-analysis] ERROR: explicit path does not exist: {p}", file=sys.stderr)
                return 2

    report = verify_analysis(
        raw_root,
        data_paths=data_list or None,
        result_paths=res_list or None,
        strict=bool(getattr(args, "strict", False)),
        write_report=write_p,
    )
    if write_trailing_dir:
        report["write_error"] = "Refused directory as write-report destination"
        report["ok"] = False
        report["verdict"] = "FAIL"
    if want_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_human_report(report))
    if report.get("write_error"):
        return 1
    return 0 if report.get("ok") else 1


def cli_check_analysis(argv: list[str] | None = None) -> int:
    """Standalone CLI entry point `research-hub-check-analysis`."""
    parser = argparse.ArgumentParser(
        prog="research-hub-check-analysis",
        description="Verify Stage 4-6 data integrity, statistical bounds, run provenance, and figure assets.",
    )
    parser.add_argument("--project", "--vault", dest="project", default=None, help="Project root (default: cwd or hub parent)")
    parser.add_argument("--data", nargs="*", default=None, help="Explicit dataset files (.csv/.tsv/.json/.jsonl)")
    parser.add_argument("--results", nargs="*", default=None, help="Explicit result files (.json/.csv/.tsv)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    parser.add_argument("--write-report", default=None, help="Write JSON report atomically inside workspace")
    parser.add_argument("--strict", action="store_true", help="Fail on WARN as well as FAIL")
    args = parser.parse_args(argv)
    return context_check_analysis(args, None)


if __name__ == "__main__":
    raise SystemExit(cli_check_analysis())
