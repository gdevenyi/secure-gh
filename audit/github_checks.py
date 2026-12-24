"""Read-only GitHub API checks for force pushes and push-access collaborators."""

from pathlib import Path
from urllib.parse import quote

from github_api import parse_paginated_json_array, run_gh_api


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
        endpoint = f"repos/{quote(owner, safe='')}/{quote(name, safe='')}/activity?activity_type=force_push"
        url = f"https://github.com/{owner}/{name}/activity?activity_type=force_push"
        try:
            raw_events = run_gh_api(endpoint, timeout, cwd)
        except RuntimeError as error:
            return {"status": "error", "url": url, "events": [], "error": str(error)}
        events = [_normalize_force_push(e) for e in raw_events if isinstance(e, dict)]
        return {"status": "ok", "url": url, "events": events, "error": None}

    def check_push_collaborators(
        self, owner: str, name: str, timeout: float, cwd: Path | None = None,
    ) -> dict:
        endpoint = f"repos/{quote(owner, safe='')}/{quote(name, safe='')}/collaborators"
        access_url = f"https://github.com/{owner}/{name}/settings/access"
        try:
            raw_users = run_gh_api(endpoint, timeout, cwd)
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


__all__ = ["GitHubAuditClient", "parse_paginated_json_array"]
