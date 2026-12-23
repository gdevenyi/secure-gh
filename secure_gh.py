"""Run gh secure --yes in each immediate child Git repository."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument(
        "--report", type=Path, default=Path("secure-gh-report.json"),
        help="JSON report path, relative to the working directory (overwritten)",
    )
    args = parser.parse_args()
    args.directory = args.directory.resolve()
    if not args.directory.is_dir():
        parser.error(f"Not a directory: {args.directory}")
    return args


def repositories(directory):
    """Recognize normal checkouts and worktrees by their .git marker."""
    return sorted(
        child for child in directory.iterdir()
        if child.is_dir() and (child / ".git").exists()
    )


def run_command(repository, command, stage):
    try:
        result = subprocess.run(
            command, cwd=repository,
            capture_output=True, text=True, errors="replace", check=False,
        )
        return {
            "repository": str(repository), "returncode": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr,
            "stage": stage, "status": "ok" if result.returncode == 0 else "failed",
        }
    except OSError as error:
        return {
            "repository": str(repository), "returncode": None,
            "stdout": "", "stderr": str(error),
            "stage": stage, "status": "failed",
        }


def secure_repository(repository):
    remote_check = run_command(repository, ["git", "remote"], "remote-check")
    if remote_check["status"] == "failed":
        return remote_check
    if not remote_check["stdout"].strip():
        return {
            **remote_check, "status": "skipped", "returncode": None,
            "reason": "No remotes configured",
        }
    print(f"Running gh secure --yes: {repository}", flush=True)
    return run_command(repository, ["gh", "secure", "--yes"], "secure")


def write_report(path, results):
    path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


def run_batch(repos, report):
    results = []
    write_report(report, results)
    for repository in repos:
        result = secure_repository(repository)
        results.append(result)
        write_report(report, results)
        reason = f" ({result['reason']})" if "reason" in result else ""
        print(f"  {result['status'].upper()}: {repository.name}{reason}", flush=True)
    failures = [row for row in results if row["status"] == "failed"]
    skipped = sum(row["status"] == "skipped" for row in results)
    print(f"{len(results)} repositories processed; {skipped} skipped; {len(failures)} failed.")
    for failure in failures:
        print(f"  FAILED: {failure['repository']} (exit: {failure['returncode']})")
    print(f"Report: {report.resolve()}")
    return int(bool(failures))


def main():
    args = parse_args()
    try:
        repos = repositories(args.directory)
    except OSError as error:
        print(f"Cannot scan directory: {error}", file=sys.stderr)
        return 2
    try:
        return run_batch(repos, args.report)
    except OSError as error:
        print(f"Cannot write report: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
