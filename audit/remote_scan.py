"""Read-only remote multi-branch scanner using the GitHub Trees and Blobs APIs."""

import base64
from urllib.parse import quote

from audit.git_scan import (
    analyze_config_blob,
    analyze_package_json_blob,
    is_config_filename,
    is_package_json,
)
from audit.models import RepoTarget
from github_api import run_gh_api, run_gh_api_object


def _safe_segment(value: str, label: str) -> str:
    if not value or value in {".", ".."} or any(ch in value for ch in "/?# \t\r\n"):
        raise RuntimeError(f"Invalid {label}: {value!r}")
    return quote(value, safe="")


def _error_result(
    branches_scanned: int,
    message: str,
    config_findings: list[dict] | None = None,
    pkg_findings: list[dict] | None = None,
) -> dict:
    return {
        "branches_scanned": branches_scanned,
        "long_config_lines": {"status": "error", "findings": config_findings or [], "error": message},
        "package_json_node_init": {"status": "error", "findings": pkg_findings or [], "error": message},
    }


def _decode_blob(blob_obj: dict) -> str:
    content = blob_obj.get("content")
    if not isinstance(content, str):
        raise RuntimeError("Missing or invalid blob content from GitHub API")
    encoding = blob_obj.get("encoding")
    if encoding == "base64":
        try:
            raw_bytes = base64.b64decode("".join(content.split()), validate=True)
        except ValueError as error:
            raise RuntimeError(f"Failed to base64-decode blob: {error}") from error
        return raw_bytes.decode("utf-8", errors="replace")
    return content


def _fetch_tree_blobs(repo_prefix: str, commit_sha: str, timeout: float) -> list[tuple[str, str]]:
    safe_sha = _safe_segment(commit_sha, "commit SHA")
    tree_obj = run_gh_api_object(f"{repo_prefix}/git/trees/{safe_sha}?recursive=1", timeout)
    if tree_obj.get("truncated"):
        raise RuntimeError(f"GitHub tree response truncated for {repo_prefix}@{commit_sha[:12]}")
    tree = tree_obj.get("tree")
    if not isinstance(tree, list):
        raise RuntimeError(f"Missing or invalid tree list for {repo_prefix}@{commit_sha[:12]}")
    blobs = []
    for entry in tree:
        if not isinstance(entry, dict) or entry.get("type") != "blob":
            continue
        sha = entry.get("sha")
        path = entry.get("path")
        if isinstance(sha, str) and isinstance(path, str):
            blobs.append((sha, path))
    return blobs


def _fetch_blob_text(
    repo_prefix: str, sha: str, timeout: float, blob_cache: dict[str, str],
) -> str:
    if sha not in blob_cache:
        safe_sha = _safe_segment(sha, "blob SHA")
        blob_cache[sha] = _decode_blob(run_gh_api_object(f"{repo_prefix}/git/blobs/{safe_sha}", timeout))
    return blob_cache[sha]


class GitHubApiScanner:
    """Scan all remote GitHub branches read-only via `gh api` trees and blobs."""

    def _scan_branch_blobs(
        self,
        repo_prefix: str,
        branch: str,
        blobs: list[tuple[str, str]],
        timeout: float,
        blob_cache: dict[str, str],
        config_cache: dict[str, dict | None],
        pkg_cache: dict[str, list[dict]],
        config_findings: list[dict],
        pkg_findings: list[dict],
    ) -> None:
        for sha, path in blobs:
            if is_config_filename(path):
                if sha not in config_cache:
                    config_cache[sha] = analyze_config_blob(
                        _fetch_blob_text(repo_prefix, sha, timeout, blob_cache),
                    )
                if config_cache[sha] is not None:
                    config_findings.append({"branch": branch, "path": path, **config_cache[sha]})
            elif is_package_json(path):
                if sha not in pkg_cache:
                    pkg_cache[sha] = analyze_package_json_blob(
                        _fetch_blob_text(repo_prefix, sha, timeout, blob_cache),
                    )
                if pkg_cache[sha]:
                    pkg_findings.append({"branch": branch, "path": path, "matches": pkg_cache[sha]})

    def scan(self, target: RepoTarget, timeout: float) -> dict:
        if not target.owner or not target.name:
            return _error_result(0, "GitHub owner and repository name are required")

        branches_scanned = 0
        config_findings: list[dict] = []
        pkg_findings: list[dict] = []
        tree_cache: dict[str, list[tuple[str, str]]] = {}
        blob_cache: dict[str, str] = {}
        config_cache: dict[str, dict | None] = {}
        pkg_cache: dict[str, list[dict]] = {}

        try:
            repo_prefix = (
                f"repos/{_safe_segment(target.owner, 'owner')}"
                f"/{_safe_segment(target.name, 'repository name')}"
            )
            branches = run_gh_api(f"{repo_prefix}/branches?per_page=100", timeout)
            for branch_entry in branches:
                if not isinstance(branch_entry, dict):
                    continue
                branch = branch_entry.get("name")
                commit = branch_entry.get("commit")
                commit_sha = commit.get("sha") if isinstance(commit, dict) else None
                if not isinstance(branch, str) or not isinstance(commit_sha, str):
                    continue
                if commit_sha not in tree_cache:
                    tree_cache[commit_sha] = _fetch_tree_blobs(repo_prefix, commit_sha, timeout)
                self._scan_branch_blobs(
                    repo_prefix, branch, tree_cache[commit_sha], timeout,
                    blob_cache, config_cache, pkg_cache, config_findings, pkg_findings,
                )
                branches_scanned += 1
        except RuntimeError as error:
            return _error_result(branches_scanned, str(error), config_findings, pkg_findings)

        return {
            "branches_scanned": branches_scanned,
            "long_config_lines": {"status": "ok", "findings": config_findings, "error": None},
            "package_json_node_init": {"status": "ok", "findings": pkg_findings, "error": None},
        }
