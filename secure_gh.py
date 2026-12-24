"""Run gh secure --yes in each immediate child Git repository."""

import argparse
import math
from pathlib import Path
import sys

from repo_utils import (
    load_report,
    remote_skip_reason,
    repositories,
    result_status,
    run_command,
    write_report,
)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument("--skip-processed", action="store_true",
                        help="Reuse successful and skipped results from the report; retry failures")
    parser.add_argument("--timeout", type=float, default=120,
                        help="Maximum seconds per command (default: 120)")
    parser.add_argument(
        "--report", type=Path, default=Path("secure-gh-report.json"),
        help="JSON report path (overwritten unless --skip-processed is used)",
    )
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a positive finite number")
    args.directory = args.directory.resolve()
    if not args.directory.is_dir():
        parser.error(f"Not a directory: {args.directory}")
    return args


def secure_repository(repository, timeout):
    remote_check = run_command(repository, ["git", "remote", "-v"], "remote-check", timeout)
    if remote_check["status"] == "failed":
        return remote_check
    reason = remote_skip_reason(remote_check["stdout"])
    if reason:
        return {
            **remote_check, "status": "skipped", "returncode": None,
            "reason": reason,
        }
    print(f"Running gh secure --yes: {repository}", flush=True)
    return run_command(repository, ["gh", "secure", "--yes"], "secure", timeout)


def print_summary(results, report):
    failures = [row for row in results if result_status(row) == "failed"]
    skipped = sum(result_status(row) == "skipped" for row in results)
    print(f"{len(results)} repositories processed; {skipped} skipped; {len(failures)} failed.")
    for failure in failures:
        print(f"  FAILED: {failure['repository']} (exit: {failure['returncode']})")
    print(f"Report: {report.resolve()}")
    return int(bool(failures))


def run_batch(repos, report, timeout, history):
    results = []
    write_report(report, list(history.values()))
    for repository in repos:
        previous = history.get(str(repository.resolve()))
        if previous and result_status(previous) in {"ok", "skipped"}:
            results.append(previous)
            print(f"  Already processed: {repository.name}", flush=True)
            continue
        result = secure_repository(repository, timeout)
        results.append(result)
        history[str(repository.resolve())] = result
        write_report(report, list(history.values()))
        reason = f" ({result['reason']})" if "reason" in result else ""
        print(f"  {result['status'].upper()}: {repository.name}{reason}", flush=True)
    return print_summary(results, report)


def main():
    args = parse_args()
    try:
        repos = repositories(args.directory)
    except OSError as error:
        print(f"Cannot scan directory: {error}", file=sys.stderr)
        return 2
    try:
        history = load_report(args.report) if args.skip_processed else {}
    except (OSError, ValueError) as error:
        print(f"Cannot load report: {error}", file=sys.stderr)
        return 2
    try:
        return run_batch(repos, args.report, args.timeout, history)
    except OSError as error:
        print(f"Cannot write report: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
