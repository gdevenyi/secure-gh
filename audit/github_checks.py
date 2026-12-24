"""Read-only GitHub API checks for force pushes and push-access collaborators."""

import json
from pathlib import Path

from repo_utils import capture_command


def parse_paginated_json_array(stdout: str) -> list[dict]:
    """Parse one or more concatenated JSON arrays from `gh api --paginate`."""
    decoder = json.JSONDecoder()
    items: list[dict] = []
    idx = 0
    length = len(stdout)
    while idx < length:
        while idx < length and stdout[idx].isspace():
            idx += 1
        if idx >= length:
            break
        try:
            chunk, idx = decoder.raw_decode(stdout, idx)
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON from gh api: {error}") from error
        if not isinstance(chunk, list):
            raise ValueError("Expected JSON array from gh api")
        items.extend(chunk)
    return items


def _run_gh_api(endpoint: str, timeout: float, cwd: Path | None) -> list[dict]:
    work_dir = cwd if cwd is not None else Path.cwd()
    try:
        code, stdout, stderr, timed_out = capture_command(
            work_dir, ["gh", "api", "--paginate", endpoint], timeout,
        )
    except OSError as error:
        raise RuntimeError(str(error)) from error
    if timed_out:
        raise RuntimeError(f"gh api timed out after {timeout:g} seconds")
    if code != 0:
        detail = stderr.strip() or stdout.strip() or f"exit code {code}"
        raise RuntimeError(detail)
    try:
        return parse_paginated_json_array(stdout)
    except ValueError as error:
        raise RuntimeError(str(error)) from error


def _normalize_force_push(event: dict) -> dict:
    actor = event.get("actor")
    actor_login = actor.get("login") if isinstance(actor, dict) else None
    return {
        "timestamp": event.get("timestamp"),
        "actor": actor_login,
        "ref": event.get("ref"),
        "before": event.get("before"),
        "after": event.get("after"),
    }


def _has_push_access(permissions: dict) -> bool:
    return bool(
        permissions.get("push")
        or permissions.get("maintain")
        or permissions.get("admin")
    )


def _normalize_collaborator(entry: dict, owner: str) -> dict | None:
    permissions = entry.get("permissions")
    if not isinstance(permissions, dict) or not _has_push_access(permissions):
        return None
    login = str(entry.get("login", ""))
    return {
        "login": login,
        "role_name": entry.get("role_name"),
        "permissions": {
            "admin": bool(permissions.get("admin")),
            "maintain": bool(permissions.get("maintain")),
            "push": bool(permissions.get("push")),
        },
        "is_repo_owner": login.lower() == owner.lower(),
    }


class GitHubAuditClient:
    """Query GitHub REST endpoints via `gh api` for security audit checks."""

    def check_force_pushes(
        self, owner: str, name: str, timeout: float, cwd: Path | None = None,
    ) -> dict:
        endpoint = f"repos/{owner}/{name}/activity?activity_type=force_push"
        url = f"https://github.com/{owner}/{name}/activity?activity_type=force_push"
        try:
            raw_events = _run_gh_api(endpoint, timeout, cwd)
        except RuntimeError as error:
            return {"status": "error", "url": url, "events": [], "error": str(error)}
        events = [_normalize_force_push(e) for e in raw_events if isinstance(e, dict)]
        return {"status": "ok", "url": url, "events": events, "error": None}

    def check_push_collaborators(
        self, owner: str, name: str, timeout: float, cwd: Path | None = None,
    ) -> dict:
        endpoint = f"repos/{owner}/{name}/collaborators"
        access_url = f"https://github.com/{owner}/{name}/settings/access"
        try:
            raw_users = _run_gh_api(endpoint, timeout, cwd)
        except RuntimeError as error:
            return {
                "status": "error",
                "access_url": access_url,
                "collaborators": [],
                "flagged_collaborators": [],
                "error": str(error),
            }
        collaborators = [
            normalized
            for entry in raw_users
            if isinstance(entry, dict)
            and (normalized := _normalize_collaborator(entry, owner)) is not None
        ]
        flagged = [c["login"] for c in collaborators if not c["is_repo_owner"]]
        return {
            "status": "ok",
            "access_url": access_url,
            "collaborators": collaborators,
            "flagged_collaborators": flagged,
            "error": None,
        }
