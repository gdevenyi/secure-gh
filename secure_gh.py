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


def secure_repository(repository):
    print(f"Running gh secure --yes: {repository}", flush=True)
    try:
        result = subprocess.run(
            ["gh", "secure", "--yes"], cwd=repository,
            capture_output=True, text=True, errors="replace", check=False,
        )
        return {
            "repository": str(repository), "returncode": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr,
        }
    except OSError as error:
        return {
            "repository": str(repository), "returncode": None,
            "stdout": "", "stderr": str(error),
        }


def write_report(path, results):
    path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


def run_batch(repos, report):
    results = []
    write_report(report, results)
    for repository in repos:
        result = secure_repository(repository)
        results.append(result)
        write_report(report, results)
        status = "OK" if result["returncode"] == 0 else "FAILED"
        print(f"  {status}: {repository.name}", flush=True)
    failures = [row for row in results if row["returncode"] != 0]
    print(f"{len(results)} repositories processed; {len(failures)} failed.")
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
