"""Audit batch runner, status evaluation, and terminal/JSON reporting."""

from pathlib import Path

from audit.github_checks import GitHubAuditClient
from audit.models import ContentScanner, RepoTarget, TargetSource
from repo_utils import write_report


def _finding_counts(checks: dict) -> dict[str, int]:
    return {
        "force_push": len(checks.get("force_pushes", {}).get("events", [])),
        "long_config": len(checks.get("long_config_lines", {}).get("findings", [])),
        "package_json": len(checks.get("package_json_node_init", {}).get("findings", [])),
        "push_collaborators": len(checks.get("push_collaborators", {}).get("flagged_collaborators", [])),
    }


def _has_findings(checks: dict) -> bool:
    return any(_finding_counts(checks).values())


def _target_label(target: RepoTarget) -> str:
    if target.local_path is not None:
        return target.local_path.name
    return target.slug or target.identifier


def _row_label(row: dict) -> str:
    repo = row["repository"]
    name = Path(repo).name if repo.startswith("/") else repo
    slug = row.get("slug")
    return f"{name} ({slug})" if slug and slug != name else name


def audit_target(
    target: RepoTarget,
    scanner: ContentScanner,
    github_client: GitHubAuditClient,
    timeout: float,
) -> dict:
    base = {
        "repository": target.identifier,
        "slug": target.slug,
        "url": target.url,
    }
    if target.skip_reason is not None:
        return {**base, "status": "skipped", "reason": target.skip_reason}
    if target.discovery_error is not None:
        return {**base, "status": "error", "error": target.discovery_error}
    if not target.owner or not target.name:
        return {**base, "status": "error", "error": "Missing GitHub owner or repository name"}

    scan_result = scanner.scan(target, timeout)
    force_pushes = github_client.check_force_pushes(
        target.owner, target.name, timeout, cwd=target.local_path,
    )
    push_collaborators = github_client.check_push_collaborators(
        target.owner, target.name, timeout, cwd=target.local_path,
    )
    checks = {
        "force_pushes": force_pushes,
        "long_config_lines": scan_result["long_config_lines"],
        "package_json_node_init": scan_result["package_json_node_init"],
        "push_collaborators": push_collaborators,
    }
    any_error = any(check.get("status") == "error" for check in checks.values())
    if any_error:
        status = "error"
    elif _has_findings(checks):
        status = "flagged"
    else:
        status = "ok"

    return {
        **base,
        "status": status,
        "branches_scanned": scan_result["branches_scanned"],
        "checks": checks,
    }


def _print_progress(target: RepoTarget, result: dict) -> None:
    label = _target_label(target)
    status = result["status"]
    if status == "skipped":
        print(f"  SKIPPED: {label} ({result['reason']})", flush=True)
    elif status == "flagged":
        counts = ", ".join(f"{k}: {v}" for k, v in _finding_counts(result["checks"]).items())
        print(f"  FLAGGED: {label} [{counts}]", flush=True)
    elif status == "error":
        detail = result.get("error") or "one or more checks failed"
        print(f"  ERROR: {label} ({detail})", flush=True)
    else:
        print(f"  OK: {label}", flush=True)


def _print_repo_findings(row: dict) -> None:
    checks = row["checks"]
    print(f"  {_row_label(row)}")
    fp = checks["force_pushes"]
    if fp["events"]:
        print(f"    - Force pushes ({len(fp['events'])}): {fp['url']}")
        for event in fp["events"]:
            actor = event["actor"] or "unknown"
            print(f"        {event['timestamp']} by {actor} on {event['ref']}")
    cfg = checks["long_config_lines"]
    if cfg["findings"]:
        print(f"    - Long *.config.* lines ({len(cfg['findings'])}):")
        for hit in cfg["findings"]:
            lines = ", ".join(str(n) for n in hit["line_numbers"])
            print(f"        {hit['branch']}: {hit['path']} (max length {hit['max_line_length']}, lines: {lines})")
    pkg = checks["package_json_node_init"]
    if pkg["findings"]:
        print(f"    - package.json 'node init' ({len(pkg['findings'])}):")
        for hit in pkg["findings"]:
            for match in hit["matches"]:
                print(f"        {hit['branch']}: {hit['path']}:{match['line']}: {match['snippet']}")
    collabs = checks["push_collaborators"]
    if collabs["flagged_collaborators"]:
        roles = {c["login"]: c.get("role_name") or "push" for c in collabs["collaborators"]}
        names = ", ".join(f"{u} ({roles.get(u, 'push')})" for u in collabs["flagged_collaborators"])
        print(f"    - Push collaborators ({len(collabs['flagged_collaborators'])}): {names} -> {collabs['access_url']}")


def _print_repo_errors(row: dict) -> None:
    print(f"  {_row_label(row)}")
    if row.get("error"):
        print(f"    - discovery: {row['error']}")
    for name, check in row.get("checks", {}).items():
        if check.get("status") == "error":
            print(f"    - {name}: {check.get('error')}")


def print_audit_summary(results: list[dict], report: Path) -> int:
    skipped = sum(row["status"] == "skipped" for row in results)
    flagged_rows = [row for row in results if _has_findings(row.get("checks", {}))]
    error_rows = [row for row in results if row["status"] == "error"]
    flagged_count = sum(row["status"] == "flagged" for row in results)

    print(
        f"\n{len(results)} repositories processed; {skipped} skipped; "
        f"{flagged_count} flagged; {len(error_rows)} errors."
    )
    if flagged_rows:
        print("\nFindings:")
        for row in flagged_rows:
            _print_repo_findings(row)
    if error_rows:
        print("\nErrors:")
        for row in error_rows:
            _print_repo_errors(row)
    print(f"\nReport: {report.resolve()}")
    return int(bool(flagged_rows or error_rows))


def run_audit_batch(
    source: TargetSource,
    scanner: ContentScanner,
    github_client: GitHubAuditClient,
    report: Path,
    timeout: float,
) -> int:
    results: list[dict] = []
    write_report(report, results)
    for target in source.discover():
        if target.skip_reason is None and target.discovery_error is None:
            print(f"Auditing: {target.identifier} ({target.slug})", flush=True)
        result = audit_target(target, scanner, github_client, timeout)
        results.append(result)
        write_report(report, results)
        _print_progress(target, result)
    return print_audit_summary(results, report)
