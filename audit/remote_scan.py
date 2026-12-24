"""Read-only remote multi-branch scanner using the GitHub Trees and Blobs APIs."""

import base64

from audit.git_scan import (
    analyze_config_blob,
    analyze_package_json_blob,
    is_config_filename,
    is_package_json,
)
from audit.models import RepoTarget
from github_api import run_gh_api, run_gh_api_object


def _error_result(branches_scanned: int, message: str) -> dict:
    return {
        "branches_scanned": branches_scanned,
        "long_config_lines": {"status": "error", "findings": [], "error": message},
        "package_json_node_init": {"status": "error", "findings": [], "error": message},
    }


def _decode_blob(blob_obj: dict) -> str:
    content = blob_obj.get("content", "")
    if not isinstance(content, str):
        return ""
    encoding = blob_obj.get("encoding")
    if encoding == "base64":
        try:
            raw_bytes = base64.b64decode(content)
        except ValueError as error:
            raise RuntimeError(f"Failed to base64-decode blob: {error}") from error
        return raw_bytes.decode("utf-8", errors="replace")
    return content


def _fetch_tree_blobs(owner: str, name: str, commit_sha: str, timeout: float) -> list[tuple[str, str]]:
    tree_obj = run_gh_api_object(f"repos/{owner}/{name}/git/trees/{commit_sha}?recursive=1", timeout)
    if tree_obj.get("truncated"):
        raise RuntimeError(f"GitHub tree response truncated for {owner}/{name}@{commit_sha[:12]}")
    blobs = []
    for entry in tree_obj.get("tree", []):
        if not isinstance(entry, dict) or entry.get("type") != "blob":
            continue
        sha = entry.get("sha")
        path = entry.get("path")
        if isinstance(sha, str) and isinstance(path, str):
            blobs.append((sha, path))
    return blobs


class GitHubApiScanner:
    """Scan all remote GitHub branches read-only via `gh api` trees and blobs."""

    def scan(self, target: RepoTarget, timeout: float) -> dict:
        if not target.owner or not target.name:
            return _error_result(0, "GitHub owner and repository name are required")

        owner, name = target.owner, target.name
        branches_scanned = 0
        config_findings: list[dict] = []
        pkg_findings: list[dict] = []
        tree_cache: dict[str, list[tuple[str, str]]] = {}
        config_cache: dict[str, dict | None] = {}
        pkg_cache: dict[str, list[dict]] = {}

        try:
            branches = run_gh_api(f"repos/{owner}/{name}/branches?per_page=100", timeout)
            for branch_entry in branches:
                if not isinstance(branch_entry, dict):
                    continue
                branch = branch_entry.get("name")
                commit = branch_entry.get("commit")
                commit_sha = commit.get("sha") if isinstance(commit, dict) else None
                if not isinstance(branch, str) or not isinstance(commit_sha, str):
                    continue
                if commit_sha not in tree_cache:
                    tree_cache[commit_sha] = _fetch_tree_blobs(owner, name, commit_sha, timeout)
                for sha, path in tree_cache[commit_sha]:
                    if is_config_filename(path):
                        if sha not in config_cache:
                            blob = _decode_blob(run_gh_api_object(f"repos/{owner}/{name}/git/blobs/{sha}", timeout))
                            config_cache[sha] = analyze_config_blob(blob)
                        hit = config_cache[sha]
                        if hit is not None:
                            config_findings.append({"branch": branch, "path": path, **hit})
                    elif is_package_json(path):
                        if sha not in pkg_cache:
                            blob = _decode_blob(run_gh_api_object(f"repos/{owner}/{name}/git/blobs/{sha}", timeout))
                            pkg_cache[sha] = analyze_package_json_blob(blob)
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
