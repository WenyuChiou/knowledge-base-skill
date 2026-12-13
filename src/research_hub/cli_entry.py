"""Keep local readers and selected-task audits independent of provider CLI initialization."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv[:1] == ["open"]:
        from research_hub.workspace.open_cli import run_open_workspace
        from research_hub.audit import audit_command

        parser = argparse.ArgumentParser(prog="research-hub")
        subparsers = parser.add_subparsers(dest="command", required=True)
        open_parser = subparsers.add_parser(
            "open",
            help="Open the local visual research workspace in your browser (no vault config required)",
        )
        open_parser.add_argument(
            "--root",
            "--dir",
            dest="root",
            default=None,
            help="Workspace directory (defaults to ~/research-hub-workspace)",
        )
        open_parser.add_argument(
            "--demo",
            action="store_true",
            help="Create the two offline sample projects if the workspace directory is new or empty",
        )
        open_parser.add_argument(
            "--port",
            type=int,
            default=8765,
            help="Localhost port for the workspace UI (default: 8765)",
        )
        open_parser.add_argument(
            "--no-browser",
            action="store_true",
            help="Print the workspace URL without opening a browser tab automatically",
        )
        open_parser.add_argument(
            "--obsidian-vault",
            default=None,
            help="Authorize metadata-only validation of this exact existing local vault; no configuration is saved",
        )
        open_parser.add_argument(
            "--library-snapshot",
            default=None,
            help="Read this exact existing local Library metadata JSON; no vault scan or configuration save",
        )
        open_parser.add_argument(
            "--human-approvals",
            "--human-approve",
            dest="human_approvals",
            action="store_true",
            help="Enable local UI decisions after an interactive operator confirmation",
        )
        args = parser.parse_args(raw_argv)
        with audit_command(None, raw_argv) as audit:
            result = run_open_workspace(args, parser)
            audit.exit_code = result
            return result

    if raw_argv[:2] not in (
        ["project", "show"],
        ["project", "list"],
        ["project", "bootstrap"],
        ["task", "audit-batch"],
        ["source", "curate-batch"],
        ["source", "screen-batch"],
    ):
        from research_hub.cli import main as legacy_main

        return legacy_main(argv)

    from research_hub.workspace.cli import add_workspace_parsers, dispatch_workspace
    from research_hub.audit import audit_command

    parser = argparse.ArgumentParser(prog="research-hub")
    add_workspace_parsers(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args(raw_argv)
    # These existing read commands accept no --audit-output. Keep the same
    # no-store audit context instead of importing provider commands to create it.
    with audit_command(None, raw_argv) as audit:
        result = dispatch_workspace(args)
        audit.exit_code = result
        return result
