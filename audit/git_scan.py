"""Read-only multi-branch Git object scanner for compromise indicators."""

import fnmatch
from pathlib import Path, PurePosixPath

from audit.models import RepoTarget
from repo_utils import capture_command

LONG_LINE_THRESHOLD = 1000
MAX_LINE_NUMBERS = 20
MAX_SNIPPET_LENGTH = 200
_NODE_INIT_NEEDLE = "node init"


def is_config_filename(path: str) -> bool:
    name = PurePosixPath(path).name
    return fnmatch.fnmatchcase(name, "?*.config.?*")


def is_package_json(path: str) -> bool:
    return PurePosixPath(path).name == "package.json"


def _shorten_ref(refname: str) -> str:
    if refname.startswith("refs/heads/"):
        return refname.removeprefix("refs/heads/")
    if refname.startswith("refs/remotes/"):
        return refname.removeprefix("refs/remotes/")
    return refname


def _run_git(repo: Path, args: list[str], timeout: float) -> str:
    try:
        code, stdout, stderr, timed_out = capture_command(repo, ["git", *args], timeout)
    except OSError as error:
        raise RuntimeError(str(error)) from error
    if timed_out:
        raise RuntimeError(f"git {args[0]} timed out after {timeout:g} seconds")
    if code != 0:
        detail = stderr.strip() or f"exit code {code}"
        raise RuntimeError(f"git {args[0]} failed: {detail}")
    return stdout


def _list_branch_refs(repo: Path, timeout: float) -> list[str]:
    output = _run_git(
        repo,
        ["for-each-ref", "--format=%(refname)%09%(objectname)%09%(symref)", "refs/heads", "refs/remotes"],
        timeout,
    )
    refs = []
    for line in output.splitlines():
        if not line:
            continue
        parts = line.split("\t")
        refname = parts[0]
        symref = parts[2] if len(parts) > 2 else ""
        if not symref:
            refs.append(refname)
    return refs


def _list_tree_blobs(repo: Path, refname: str, timeout: float) -> list[tuple[str, str]]:
    output = _run_git(repo, ["ls-tree", "-r", "-z", refname], timeout)
    blobs = []
    for entry in output.split("\0"):
        if not entry or "\t" not in entry:
            continue
        meta, path = entry.split("\t", 1)
        fields = meta.split(" ")
        if len(fields) >= 3 and fields[1] == "blob":
            blobs.append((fields[2], path))
    return blobs


def _split_lf_lines(content: str) -> list[str]:
    if not content:
        return []
    lines = content.split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line.removesuffix("\r") for line in lines]


def _analyze_config_blob(content: str) -> dict | None:
    line_numbers = []
    max_length = 0
    for idx, line in enumerate(_split_lf_lines(content), start=1):
        length = len(line)
        if length > LONG_LINE_THRESHOLD:
            line_numbers.append(idx)
            if length > max_length:
                max_length = length
    if not line_numbers:
        return None
    return {
        "max_line_length": max_length,
        "long_line_count": len(line_numbers),
        "line_numbers": line_numbers[:MAX_LINE_NUMBERS],
    }


def _analyze_package_json_blob(content: str) -> list[dict]:
    matches = []
    for idx, line in enumerate(_split_lf_lines(content), start=1):
        if _NODE_INIT_NEEDLE in line.lower():
            matches.append({"line": idx, "snippet": line.strip()[:MAX_SNIPPET_LENGTH]})
    return matches


def _error_result(branches_scanned: int, message: str) -> dict:
    return {
        "branches_scanned": branches_scanned,
        "long_config_lines": {"status": "error", "findings": [], "error": message},
        "package_json_node_init": {"status": "error", "findings": [], "error": message},
    }


class LocalGitScanner:
    """Scan all local and remote-tracking branches read-only via git objects."""

    def scan(self, target: RepoTarget, timeout: float) -> dict:
        if target.local_path is None:
            return _error_result(0, "Local repository path is required for LocalGitScanner")

        repo = target.local_path
        branches_scanned = 0
        config_findings: list[dict] = []
        pkg_findings: list[dict] = []
        config_cache: dict[str, dict | None] = {}
        pkg_cache: dict[str, list[dict]] = {}

        try:
            refs = _list_branch_refs(repo, timeout)
            for refname in refs:
                branch = _shorten_ref(refname)
                for sha, path in _list_tree_blobs(repo, refname, timeout):
                    if is_config_filename(path):
                        if sha not in config_cache:
                            blob = _run_git(repo, ["cat-file", "-p", sha], timeout)
                            config_cache[sha] = _analyze_config_blob(blob)
                        hit = config_cache[sha]
                        if hit is not None:
                            config_findings.append({"branch": branch, "path": path, **hit})
                    elif is_package_json(path):
                        if sha not in pkg_cache:
                            blob = _run_git(repo, ["cat-file", "-p", sha], timeout)
                            pkg_cache[sha] = _analyze_package_json_blob(blob)
                        matches = pkg_cache[sha]
                        if matches:
                            pkg_findings.append({"branch": branch, "path": path, "matches": matches})
                branches_scanned += 1
        except RuntimeError as error:
            return _error_result(branches_scanned, str(error))

        return {
            "branches_scanned": branches_scanned,
            "long_config_lines": {"status": "ok", "findings": config_findings, "error": None},
            "package_json_node_init": {"status": "ok", "findings": pkg_findings, "error": None},
        }
