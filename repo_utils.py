"""Shared Git repository discovery, subprocess, GitHub remote, and report helpers."""

import json
import os
from pathlib import Path
import re
import signal
import subprocess
from urllib.parse import urlsplit

_SCP_GITHUB_RE = re.compile(r"^(?:[^/@:]+@)?github\.com:([^/].+)\Z", re.IGNORECASE)
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_.-]*/[A-Za-z0-9_.][A-Za-z0-9_.-]*\Z")
_GITHUB_SCHEMES = {"https", "http", "ssh", "git"}


def repositories(directory: Path) -> list[Path]:
    """Recognize normal checkouts and worktrees by their .git marker."""
    return sorted(
        child for child in directory.iterdir()
        if child.is_dir() and (child / ".git").exists()
    )


def stop_process_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def capture_command(
    cwd: Path, command: list[str], timeout: float,
) -> tuple[int, str, str, bool]:
    with subprocess.Popen(
        command, cwd=cwd, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", start_new_session=True,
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


def run_command(cwd: Path, command: list[str], stage: str, timeout: float) -> dict:
    try:
        code, stdout, stderr, timed_out = capture_command(cwd, command, timeout)
        reason = {"reason": f"Timed out after {timeout:g} seconds"} if timed_out else {}
        return {
            "repository": str(cwd), "returncode": code,
            "stdout": stdout, "stderr": stderr,
            "stage": stage, "status": "ok" if code == 0 and not timed_out else "failed",
            **reason,
        }
    except OSError as error:
        return {
            "repository": str(cwd), "returncode": None,
            "stdout": "", "stderr": str(error),
            "stage": stage, "status": "failed",
        }


def _extract_github_path(url: str) -> str | None:
    if "://" not in url:
        match = _SCP_GITHUB_RE.match(url)
        return match.group(1) if match else None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme.lower() not in _GITHUB_SCHEMES:
        return None
    if (parsed.hostname or "").lower() != "github.com":
        return None
    if parsed.query or parsed.fragment:
        return None
    return parsed.path


def parse_github_slug(url: str) -> tuple[str, str] | None:
    raw_path = _extract_github_path(url)
    if not raw_path:
        return None
    cleaned = raw_path.strip("/")
    if cleaned.lower().endswith(".git"):
        cleaned = cleaned[:-4]
    if not is_repo_slug(cleaned):
        return None
    owner, name = cleaned.split("/", 1)
    return owner, name


def is_github_url(url: str) -> bool:
    return parse_github_slug(url) is not None


def extract_github_remote(output: str) -> tuple[str, str, str] | None:
    first_match = None
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 3 or fields[-1] != "(fetch)":
            continue
        slug = parse_github_slug(fields[1])
        if not slug:
            continue
        candidate = (fields[0], slug[0], slug[1])
        if fields[0] == "origin":
            return candidate
        if first_match is None:
            first_match = candidate
    return first_match


def remote_skip_reason(output: str) -> str | None:
    if not output.strip():
        return "No remotes configured"
    if extract_github_remote(output) is not None:
        return None
    return "No github.com remotes configured"


def write_report(path: Path, results: list[dict]) -> None:
    path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


def result_status(result: dict) -> str:
    return result.get("status", "ok" if result["returncode"] == 0 else "failed")


def is_repo_slug(value: str) -> bool:
    if not _REPO_SLUG_RE.match(value):
        return False
    owner, name = value.split("/", 1)
    return owner not in {".", ".."} and name not in {".", ".."}


def report_key(identifier: str) -> str:
    path = Path(identifier)
    return str(path.resolve()) if path.is_absolute() else identifier


def valid_report_row(row: object) -> bool:
    return (
        isinstance(row, dict)
        and isinstance(row.get("repository"), str)
        and (Path(row["repository"]).is_absolute() or is_repo_slug(row["repository"]))
        and "returncode" in row
        and (row["returncode"] is None or type(row["returncode"]) is int)
        and row.get("status") in {None, "ok", "failed", "skipped"}
    )


def load_report(path: Path) -> dict[str, dict]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(rows, list) or not all(valid_report_row(row) for row in rows):
        raise ValueError("Expected a list of repository result records")
    return {report_key(row["repository"]): row for row in rows}
