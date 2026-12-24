# Repository Compromise Audit Design

**Date:** 2026-12-24
**Status:** Draft (pending approval)

## Intent & Why

Provide a repeatable, read-only security audit across GitHub repositories to detect indicators of repository compromise and review push access:

1. **Force-push activity:** Check GitHub's force-push activity feed (`<repo>/activity?activity_type=force_push`).
2. **Suspicious long lines in config files:** Across every branch, find any `*.config.*` file containing a line longer than 1,000 characters (equivalent to `awk 'length > 1000 {print FILENAME}' *.config.*`, extended safely across branches and subdirectories).
3. **Suspicious `package.json` entries:** Across every branch, search `package.json` files for `"node init"`.
4. **Push-access review:** Report collaborators with push/maintain/admin access along with the repository's `<repo>/settings/access` URL so unneeded collaborators can be removed manually.

The initial implementation targets immediate child Git repositories in a local directory (matching `secure-gh`'s existing workflow) while using clean target-discovery and scanning abstractions so scanning all repositories on a GitHub account or organization can be added later without rewriting the runner, report format, or CLI output.

## Goals, Non-Goals, and Anti-Goals

### Goals
- Run all four checks read-only without mutating working trees, Git refs, or GitHub settings.
- Reuse an existing `secure-gh-report.json` when available to skip directories already known not to work (`skipped` or `failed`).
- Produce both a concise, actionable terminal report (highlighting flagged repos and links) and a structured JSON report updated incrementally after each repository.
- Preserve 100% backward compatibility with `secure_gh.py`, `run_all.sh`, `run_better_code_better_science.sh`, and their tests.
- Keep target discovery and branch content scanning behind narrow interfaces so a future GitHub-wide mode (`--all-repos` / `--org`) plugs in cleanly.

### Non-Goals
- Automatically removing collaborators or modifying repository permissions.
- Running `git fetch` automatically (the local audit inspects existing local and remote-tracking refs as-is).
- Scanning all GitHub account/organization repositories in this first release (designed for, deferred).
- Running `gh secure --yes` during an audit.

### Anti-Goals
- Checking out branches or modifying any files in scanned repositories.
- Overwriting or corrupting `secure-gh-report.json` (which `secure_gh.py --skip-processed` relies on).
- Failing an entire repository or batch because one check (such as a `403` on `/collaborators`) fails.
- Flagging personal repositories solely because the repository owner has push access to their own repository.

## Constraints

- Python >= 3.11, stdlib-only runtime dependencies (no new third-party dependencies in `pyproject.toml`), managed with `uv` (`uv run`).
- Clean, modular code with short functions/methods.
- No code or imports in any `__init__.py` file (any package `__init__.py` must remain empty).
- Requires `git` and authenticated `gh` CLI (same runtime requirements as `secure_gh.py`).
- All external commands must be timeout-bounded with process-group cleanup on timeout, receiving no interactive stdin (`DEVNULL`).
- Test-driven development with `pytest` using function-based tests, fixtures, and fake `gh` executables (no network calls or real GitHub mutations in tests).

## Approaches Considered

### Option A: Separate `audit_gh.py` CLI + shared utilities + modular `audit/` backend (Selected)
Extract shared utilities (GitHub URL/slug parsing, child `.git` discovery, timeout-bounded subprocess runner, `secure-gh-report.json` loading) into `repo_utils.py`, implement the audit backend in small modules under `audit/` (with an empty `audit/__init__.py`), expose `audit_gh.py`, and add matching wrappers (`audit_all.sh`, `audit_better_code_better_science.sh`).
- **Tradeoffs:** Adds a second CLI entry point and wrapper pair, but keeps `secure-gh-report.json` and `secure-gh-audit-report.json` completely isolated, keeps CLI flags clean, and gives a natural home for future `--all-repos` / `--org` modes that do not operate on a local directory.

### Option B: Add `--audit` mode directly to `secure_gh.py`
Reuse `secure_gh.py` and the existing `run_all.sh` / `run_better_code_better_science.sh` wrappers via an `--audit` flag.
- **Tradeoffs:** Fewer entry points, but existing wrappers hardcode `--report "$target_dir/secure-gh-report.json"`, creating report-collision risk with `secure_gh.py --skip-processed`, and future non-local `--all-repos` options fit awkwardly next to `secure_gh.py`'s local-directory workflow.

### Option C: Convert `secure_gh.py` to `secure` / `audit` subcommands (Ruled out)
- **Tradeoffs:** Breaks existing `secure_gh.py <dir>` invocations and wrapper scripts.

## Design

### Module Layout

- `repo_utils.py` — Shared helpers used by both `secure_gh.py` and `audit_gh.py`:
  - `repositories(directory)`
  - `stop_process_group`, `capture_command`, `run_command`
  - `parse_github_slug(url) -> tuple[str, str] | None` and `is_github_url(url) -> bool`
  - `extract_github_remote(remote_v_output) -> tuple[str, str, str] | None` (prefers `origin` if multiple GitHub fetch remotes exist; otherwise first GitHub fetch remote)
  - `result_status`, `valid_report_row`, `load_report`, `write_report`
- `secure_gh.py` — Refactored to import shared helpers from `repo_utils.py` with unchanged CLI, report format, and behavior.
- `audit/__init__.py` — Strictly empty file (0 bytes).
- `audit/models.py` — Data structures and narrow protocols:
  - `RepoTarget`: `owner: str | None`, `name: str | None`, `local_path: Path | None = None`, `remote_name: str | None = None`, `skip_reason: str | None = None`, `discovery_error: str | None = None`, with helper properties `slug` (`owner/name`), `url` (`https://github.com/owner/name`), and `identifier` (`str(local_path)` if present else `slug`).
  - `TargetSource` protocol: `discover() -> list[RepoTarget]`
  - `ContentScanner` protocol: `scan(target: RepoTarget, timeout: float) -> dict`
- `audit/sources.py` — `LocalFolderSource`:
  - Discovers immediate child `.git` directories via `repositories(directory)`.
  - Consults loaded `secure-gh-report.json` history (when available and enabled) keyed by `str(repo.resolve())`:
    - If a repo appears with `status` in `{"skipped", "failed"}`, emits a skipped `RepoTarget` with a reason referencing the secure-gh report (e.g., `Skipped per secure-gh report (status: skipped, reason: No remotes configured)` or `(status: failed, stage: secure)`), without running `git remote -v` or any audit checks.
    - If a repo appears with `status == "ok"` OR is absent from the secure-gh report, runs `git remote -v` to resolve `(remote_name, owner, repo)` (marking non-GitHub/no-remote repos as skipped, and failed `git remote -v` as a discovery error).
- `audit/git_scan.py` — `LocalGitScanner` (read-only Git object inspection):
  - Enumerates all local and remote-tracking branches via `git for-each-ref --format=%(refname)%09%(objectname)%09%(symref) refs/heads refs/remotes`, skipping symbolic refs (such as `refs/remotes/origin/HEAD`).
  - Shortens ref names for reporting (`refs/heads/main` -> `main`, `refs/remotes/origin/main` -> `origin/main`).
  - For each ref, runs `git ls-tree -r -z <ref>` to inspect all blobs in the tree without touching the working tree.
  - Matches files anywhere in the repository tree whose basename matches `*.config.*` (case-sensitive glob via `fnmatch`, requiring at least one character before `.config.` and after `.config.`) or whose basename is `package.json`.
  - Caches blob inspection by blob SHA within a repository so identical blobs shared across many branches are read only once via `git cat-file -p <sha>`.
  - **Long config line check (`long_config_lines`):** Decodes UTF-8 (`errors="replace"`), splits lines, and flags any file with at least one line where `len(line) > 1000`. Records `branch`, `path`, `max_line_length`, `long_line_count`, and `line_numbers` (1-based, capped at first 20 line numbers in report).
  - **Package JSON check (`package_json_node_init`):** Searches lines case-insensitively for `"node init"`. Records `branch`, `path`, `matches` (list of `{"line": <1-based>, "snippet": <trimmed line capped to 200 chars>}`).
  - Repositories with zero branches (e.g., freshly initialized repos with no commits) complete cleanly with `branches_scanned: 0` and no findings.
- `audit/github_checks.py` — `GitHubAuditClient` (read-only `gh api` checks):
  - Parses single or paginated concatenated JSON arrays from `gh api --paginate` output using `json.JSONDecoder().raw_decode` (avoiding dependency on `--slurp`).
  - **Force-push check (`force_pushes`):** Calls `gh api --paginate repos/{owner}/{repo}/activity?activity_type=force_push`. Records `status` (`"ok"` or `"error"`), `url` (`https://github.com/{owner}/{repo}/activity?activity_type=force_push`), `events` (each with `timestamp`, `actor`, `ref`, `before`, `after`), and `error` if the command fails/times out or returns invalid JSON.
  - **Push-access collaborators check (`push_collaborators`):** Calls `gh api --paginate repos/{owner}/{repo}/collaborators`. Filters to collaborators with `permissions.push`, `permissions.maintain`, or `permissions.admin` truthy. Records `status`, `access_url` (`https://github.com/{owner}/{repo}/settings/access`), `collaborators` (each with `login`, `role_name`, `permissions`, `is_repo_owner`), and `flagged_collaborators` (the subset where `login.lower() != owner.lower()`).
- `audit/runner.py` — Audit orchestration, JSON report writing, and terminal reporting:
  - Runs discovery, then for each `RepoTarget`:
    - Skipped targets are recorded with `status: "skipped"` and `reason`.
    - Discovery errors are recorded with `status: "error"` and `error`.
    - Valid targets run `ContentScanner.scan(...)` and `GitHubAuditClient` checks independently so one check failing does not skip the others.
  - Per-repository `status`:
    - `"skipped"`: skipped before checks ran
    - `"error"`: discovery failed or one or more checks errored (even if other checks also produced findings; findings are still preserved in the record)
    - `"flagged"`: all checks succeeded and at least one finding exists (`force_pushes.events`, `long_config_lines.findings`, `package_json_node_init.findings`, or `push_collaborators.flagged_collaborators` is non-empty)
    - `"ok"`: all checks succeeded with zero findings
  - Writes the JSON report incrementally after each completed repository (and an initial empty list `[]` before starting, so unwritable report paths fail fast with exit code `2` before running commands).
- `audit_gh.py` — CLI entry point:
  - Arguments:
    - `directory` (optional positional `Path`, default `Path.cwd()`)
    - `--report PATH` (default: `Path("secure-gh-audit-report.json")`)
    - `--secure-report PATH` (optional path to `secure-gh-report.json`; if omitted, automatically uses `<directory>/secure-gh-report.json` when that file exists)
    - `--no-secure-report` (flag to disable automatic `secure-gh-report.json` loading)
    - `--timeout FLOAT` (positive finite seconds per command, default `120`)
  - Exit codes:
    - `0`: completed with zero findings and zero errors (including empty directory or all skipped)
    - `1`: completed with one or more flagged repositories and/or check errors
    - `2`: invalid arguments, unreadable directory, unwritable report path, or invalid/unreadable `secure-gh-report.json` (when explicitly specified or present by default)
- Wrappers:
  - `audit_all.sh` — Scans `~/Dropbox/code`, writes `~/Dropbox/code/secure-gh-audit-report.json`, forwards extra CLI options, preserves exit code.
  - `audit_better_code_better_science.sh` — Scans `~/Dropbox/Code/BetterCodeBetterScience`, writes `.../secure-gh-audit-report.json`, forwards extra CLI options, preserves exit code.

### JSON Report Schema (per repository record)

```json
{
  "repository": "/abs/path/to/repo",
  "slug": "owner/repo",
  "url": "https://github.com/owner/repo",
  "status": "ok | flagged | skipped | error",
  "reason": "optional skip reason",
  "error": "optional discovery error",
  "branches_scanned": 3,
  "checks": {
    "force_pushes": {
      "status": "ok | error",
      "url": "https://github.com/owner/repo/activity?activity_type=force_push",
      "events": [],
      "error": null
    },
    "long_config_lines": {
      "status": "ok | error",
      "findings": [
        {
          "branch": "main",
          "path": "vite.config.js",
          "max_line_length": 1450,
          "long_line_count": 1,
          "line_numbers": [12]
        }
      ],
      "error": null
    },
    "package_json_node_init": {
      "status": "ok | error",
      "findings": [
        {
          "branch": "feature/x",
          "path": "package.json",
          "matches": [
            {"line": 8, "snippet": "\"postinstall\": \"node init\""}
          ]
        }
      ],
      "error": null
    },
    "push_collaborators": {
      "status": "ok | error",
      "access_url": "https://github.com/owner/repo/settings/access",
      "collaborators": [
        {
          "login": "alice",
          "role_name": "write",
          "permissions": {"admin": false, "maintain": false, "push": true},
          "is_repo_owner": false
        }
      ],
      "flagged_collaborators": ["alice"],
      "error": null
    }
  }
}
```

Skipped and discovery-error records omit `checks` (or set `checks: {}`) and include `reason` or `error` cleanly.

### Terminal Output Sketch

```text
Auditing: /Users/poldrack/Dropbox/code/my-app (owner/my-app)
  FLAGGED: my-app [force_push: 1, long_config: 1, package_json: 0, push_collaborators: 1]
  SKIPPED: old-local (Skipped per secure-gh report: status=skipped, No remotes configured)
Auditing: /Users/poldrack/Dropbox/code/clean-repo (owner/clean-repo)
  OK: clean-repo

3 repositories processed; 1 skipped; 1 flagged; 0 errors.

Findings:
  my-app (owner/my-app)
    - Force pushes (1): https://github.com/owner/my-app/activity?activity_type=force_push
        2026-12-20T12:00:00Z by bob on refs/heads/main
    - Long *.config.* lines (1):
        main: vite.config.js (max length 1450, lines: 12)
    - Push collaborators (1): alice (write) -> https://github.com/owner/my-app/settings/access

Report: /Users/poldrack/Dropbox/code/secure-gh-audit-report.json
```

### Extension Path for All GitHub Repos (Future)

Adding `--all-repos` / `--org <org>` later requires only:
1. A `GitHubAccountSource` implementing `TargetSource.discover()` via `gh api --paginate /user/repos` (or `/orgs/{org}/repos`), returning `RepoTarget(owner=..., name=..., local_path=None)`.
2. A `RemoteContentScanner` implementing `ContentScanner.scan(target, timeout)` (e.g., via GitHub trees/blobs API or temporary bare/blobless clone).
3. Selecting the source + scanner in `audit_gh.py` CLI parsing.

`GitHubAuditClient`, `audit/runner.py`, the JSON report schema, and terminal formatting work unchanged.

## Decisions Made (Builder Calls)

The following defaults were chosen to keep behavior predictable and can be adjusted before implementation:
- `secure-gh-report.json` is auto-discovered at `<directory>/secure-gh-report.json` unless `--secure-report` or `--no-secure-report` is given; both `skipped` and `failed` entries in that report are skipped by default.
- If multiple `github.com` fetch remotes exist in a repo, `origin` is preferred; otherwise the first `github.com` fetch remote is used.
- For `push_collaborators`, the repository owner (`login.lower() == owner.lower()`) is recorded in `collaborators` but excluded from `flagged_collaborators` so personal repos are not all flagged by default.
- Exit code `1` is returned when any repo is flagged or any check errors; `0` when completely clean; `2` for CLI/IO/invalid-report errors.

## Left to the Builder

- Exact helper function decomposition within each module (keeping functions short and modular).
- Exact error message wording and truncation formatting for terminal output.
- Test fixture organization across `tests/test_cli.py`, `tests/test_wrapper.py`, and new audit test modules (`tests/test_repo_utils.py`, `tests/test_audit.py`, etc.).
