"""Audit immediate child GitHub repositories for compromise indicators and push access."""

import argparse
import math
from pathlib import Path
import sys

from audit.git_scan import LocalGitScanner
from audit.github_checks import GitHubAuditClient
from audit.runner import run_audit_batch
from audit.sources import LocalFolderSource
from repo_utils import load_report, repositories


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument(
        "--report", type=Path, default=Path("secure-gh-audit-report.json"),
        help="JSON audit report path (default: secure-gh-audit-report.json)",
    )
    parser.add_argument(
        "--secure-report", type=Path, default=None,
        help="Path to secure-gh-report.json to skip failed/skipped repos (defaults to <directory>/secure-gh-report.json if present)",
    )
    parser.add_argument(
        "--no-secure-report", action="store_true",
        help="Do not load secure-gh-report.json even if present in the target directory",
    )
    parser.add_argument(
        "--timeout", type=float, default=120,
        help="Maximum seconds per command (default: 120)",
    )
    args = parser.parse_args(argv)
    if args.secure_report is not None and args.no_secure_report:
        parser.error("--secure-report cannot be combined with --no-secure-report")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a positive finite number")
    args.directory = args.directory.resolve()
    if not args.directory.is_dir():
        parser.error(f"Not a directory: {args.directory}")
    return args


def _resolve_secure_report_path(
    directory: Path, secure_report: Path | None, no_secure_report: bool,
) -> Path | None:
    if no_secure_report:
        return None
    if secure_report is not None:
        if not secure_report.exists():
            raise FileNotFoundError(f"Secure report not found: {secure_report}")
        return secure_report
    default_report = directory / "secure-gh-report.json"
    return default_report if default_report.exists() else None


def load_secure_history(
    directory: Path, secure_report: Path | None, no_secure_report: bool,
) -> dict[str, dict]:
    path = _resolve_secure_report_path(directory, secure_report, no_secure_report)
    return load_report(path) if path is not None else {}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        repositories(args.directory)
    except OSError as error:
        print(f"Cannot scan directory: {error}", file=sys.stderr)
        return 2
    try:
        secure_path = _resolve_secure_report_path(
            args.directory, args.secure_report, args.no_secure_report,
        )
        if secure_path is not None and args.report.resolve() == secure_path.resolve():
            print(
                f"Audit --report path cannot overwrite loaded secure-gh report: {secure_path.resolve()}",
                file=sys.stderr,
            )
            return 2
        secure_history = load_report(secure_path) if secure_path is not None else {}
    except (OSError, ValueError) as error:
        print(f"Cannot load secure-gh report: {error}", file=sys.stderr)
        return 2

    source = LocalFolderSource(args.directory, args.timeout, secure_history=secure_history)
    scanner = LocalGitScanner()
    github_client = GitHubAuditClient()
    try:
        return run_audit_batch(source, scanner, github_client, args.report, args.timeout)
    except OSError as error:
        print(f"Cannot write report: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
