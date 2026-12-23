"""Run gh secure --yes in each immediate child Git repository."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from urllib.parse import urlsplit


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument("--timeout", type=float, default=120,
                        help="Maximum seconds per command (default: 120)")
    parser.add_argument(
        "--report", type=Path, default=Path("secure-gh-report.json"),
        help="JSON report path, relative to the working directory (overwritten)",
    )
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a positive finite number")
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


def stop_process_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def capture_command(repository, command, timeout):
    with subprocess.Popen(
        command, cwd=repository, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
            return process.returncode, stdout, stderr, False
        except subprocess.TimeoutExpired:
            stop_process_group(process)
            stdout, stderr = process.communicate()
            return process.returncode, stdout, stderr, True
        except BaseException:
            stop_process_group(process)
            process.wait()
            raise


def run_command(repository, command, stage, timeout):
    try:
        code, stdout, stderr, timed_out = capture_command(
            repository, command, timeout,
        )
        reason = {"reason": f"Timed out after {timeout:g} seconds"} if timed_out else {}
        return {
            "repository": str(repository), "returncode": code,
            "stdout": stdout, "stderr": stderr,
            "stage": stage, "status": "ok" if code == 0 and not timed_out else "failed",
            **reason,
        }
    except OSError as error:
        return {
            "repository": str(repository), "returncode": None,
            "stdout": "", "stderr": str(error),
            "stage": stage, "status": "failed",
        }


def is_github_url(url):
    if "://" not in url:
        return bool(re.match(r"^(?:[^/@:]+@)?github\.com:[^/].+", url, re.IGNORECASE))
    try:
        parsed = urlsplit(url)
        return parsed.scheme in {"https", "http", "ssh", "git"} and parsed.hostname == "github.com"
    except ValueError:
        return False


def remote_skip_reason(output):
    if not output.strip():
        return "No remotes configured"
    for line in output.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[-1] == "(fetch)" and is_github_url(fields[1]):
            return None
    return "No github.com remotes configured"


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


def write_report(path, results):
    path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


def run_batch(repos, report, timeout):
    results = []
    write_report(report, results)
    for repository in repos:
        result = secure_repository(repository, timeout)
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
        return run_batch(repos, args.report, args.timeout)
    except OSError as error:
        print(f"Cannot write report: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
