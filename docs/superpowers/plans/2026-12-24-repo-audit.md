# Repository Compromise Audit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a read-only `audit_gh.py` CLI (with shared utilities, modular `audit/` backend, `secure-gh-report.json` pre-filtering, and shell wrappers) that checks local GitHub repositories for force-push activity, `*.config.*` lines over 1,000 characters across every branch, `"node init"` in `package.json` across every branch, and collaborators with push/maintain/admin access.

**Architecture:** Extract shared subprocess, remote-parsing, repository-discovery, and report-I/O helpers from `secure_gh.py` into `repo_utils.py`. Build the audit engine in small modules under `audit/` (with an empty `audit/__init__.py`) around `RepoTarget`, `TargetSource`, and `ContentScanner` protocols so a future `--all-repos` / `--org` mode only needs a new target source and remote scanner. Expose the CLI in `audit_gh.py` alongside `audit_all.sh` and `audit_better_code_better_science.sh`.

**Tech Stack:** Python >= 3.11 (stdlib only), `uv` (`uv run`), `pytest`, `git`, `gh` CLI.

**Spec:** `docs/superpowers/specs/2026-12-24-repo-audit-design.md`

## Global Constraints

- Python >= 3.11; stdlib-only runtime dependencies (do not add runtime dependencies to `pyproject.toml`).
- Use `uv` and `uv run` for all local commands (`uv run pytest`, `uv run python`).
- Clean, modular code; prefer shorter functions/methods over longer ones.
- **FORBIDDEN:** Any code or imports in `__init__.py` files (`audit/__init__.py` must be 0 bytes).
- **TDD (NON-NEGOTIABLE):** Use function-based `pytest` tests and fixtures; write failing tests first, verify RED, commit tests before implementation, implement to GREEN, then commit implementation.
- All external commands must run with `stdin=subprocess.DEVNULL`, `start_new_session=True`, a positive finite timeout, and process-group SIGKILL cleanup on timeout.
- Never mutate scanned repositories (no `git checkout`, `git fetch`, or working-tree edits) and never overwrite `secure-gh-report.json`.
- Preserve 100% backward compatibility with `secure_gh.py`, `run_all.sh`, `run_better_code_better_science.sh`, and existing tests.

## Review Focus

1. **Paginated `gh api --paginate` concatenated JSON arrays (`[...][...]`):** `json.loads()` fails on multi-page output; `audit/github_checks.py` must decode concatenated JSON arrays with `json.JSONDecoder().raw_decode` (pinned in Task 4).
2. **Special filenames and `*.config.*` boundaries in Git trees:** Paths with spaces/subdirectories must be read with `git ls-tree -r -z` (never C-quoted), and basename matching must require at least one character on each side of `.config.` (`?*.config.?*`) so `.config.js` and `app.config.` do not false-positive (pinned in Task 3).
3. **Dirty working trees, symbolic remote HEAD refs, and unborn/empty repos:** Scanning must leave dirty working trees untouched, skip symbolic refs like `refs/remotes/origin/HEAD` so branches are not double-counted, and handle 0-commit repos cleanly with `branches_scanned == 0` (pinned in Task 3).
4. **Partial API failure alongside valid findings:** If `/collaborators` returns HTTP 403 (or times out) while force pushes or local git scans succeed, all other checks must still run and keep their findings, while the repo status is `"error"` (pinned in Task 5).
5. **Multiple GitHub remotes and URL edge cases:** `extract_github_remote` must prefer `origin` over other GitHub fetch remotes, strip only trailing `.git` (using `removesuffix(".git")`, never `rstrip`), handle trailing slashes and case-insensitive `GitHub.com`, and reject lookalike hosts (pinned in Task 1).

---

### Task 1: Shared Utilities (`repo_utils.py`) & `secure_gh.py` Refactor

**Files:**
- Create: `repo_utils.py`
- Modify: `secure_gh.py`
- Create: `tests/test_repo_utils.py`

**Interfaces:**
- Produces (`repo_utils.py`):
  - `repositories(directory: Path) -> list[Path]`
  - `stop_process_group(process: subprocess.Popen) -> None`
  - `capture_command(cwd: Path, command: list[str], timeout: float) -> tuple[int, str, str, bool]`
  - `run_command(cwd: Path, command: list[str], stage: str, timeout: float) -> dict`
  - `parse_github_slug(url: str) -> tuple[str, str] | None`
  - `is_github_url(url: str) -> bool`
  - `remote_skip_reason(output: str) -> str | None`
  - `extract_github_remote(output: str) -> tuple[str, str, str] | None`
  - `result_status(result: dict) -> str`
  - `valid_report_row(row: object) -> bool`
  - `load_report(path: Path) -> dict[str, dict]`
  - `write_report(path: Path, results: list[dict]) -> None`

- [ ] **Step 1: Write failing unit tests in `tests/test_repo_utils.py`**

```python
import pytest

from repo_utils import extract_github_remote, is_github_url, parse_github_slug


@pytest.mark.parametrize("url, expected", [
    ("https://github.com/owner/repo.git", ("owner", "repo")),
    ("https://github.com/owner/repo", ("owner", "repo")),
    ("https://github.com/owner/repo/", ("owner", "repo")),
    ("https://GitHub.com/Owner/my-git.git", ("Owner", "my-git")),
    ("http://github.com/owner/toolkit.git", ("owner", "toolkit")),
    ("ssh://git@github.com/owner/repo.git", ("owner", "repo")),
    ("git://github.com/owner/repo.git", ("owner", "repo")),
    ("git@github.com:owner/repo.git", ("owner", "repo")),
    ("git@GitHub.com:owner/widget", ("owner", "widget")),
    ("github.com:owner/repo.git", ("owner", "repo")),
])
def test_parse_github_slug_valid(url, expected):
    assert parse_github_slug(url) == expected
    assert is_github_url(url) is True


@pytest.mark.parametrize("url", [
    "git@bitbucket.org:team/repo.git",
    "https://gitlab.com/team/repo.git",
    "https://github.com.example.org/team/repo.git",
    "/tmp/github.com/repo.git",
    "https://github.com/only-owner",
    "https://github.com/owner/repo/extra",
    "git@github.com:only-owner",
    "ftp://github.com/owner/repo.git",
])
def test_parse_github_slug_invalid(url):
    assert parse_github_slug(url) is None
    assert is_github_url(url) is False


def test_extract_github_remote_prefers_origin():
    output = (
        "upstream\thttps://github.com/org/upstream.git (fetch)\n"
        "upstream\thttps://github.com/org/upstream.git (push)\n"
        "origin\tgit@github.com:me/fork.git (fetch)\n"
        "origin\tgit@github.com:me/fork.git (push)\n"
    )
    assert extract_github_remote(output) == ("origin", "me", "fork")


def test_extract_github_remote_falls_back_to_first_fetch_remote():
    output = (
        "bitbucket\tgit@bitbucket.org:me/repo.git (fetch)\n"
        "gh\thttps://github.com/me/repo.git (push)\n"
        "upstream\thttps://github.com/org/repo.git (fetch)\n"
    )
    assert extract_github_remote(output) == ("upstream", "org", "repo")


def test_extract_github_remote_returns_none_when_absent():
    assert extract_github_remote("") is None
    assert extract_github_remote("origin\thttps://gitlab.com/a/b.git (fetch)\n") is None
```

- [ ] **Step 2: Run tests to verify RED**

Run: `uv run pytest tests/test_repo_utils.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repo_utils'`)

- [ ] **Step 3: Commit failing tests**

```bash
git add tests/test_repo_utils.py
git commit -m "test: define shared GitHub URL and remote parsing helpers"
```

- [ ] **Step 4: Implement `repo_utils.py` and refactor `secure_gh.py` to import from it**

Implement the functions listed in `Produces` inside `repo_utils.py`:
- Move `repositories`, `stop_process_group`, `capture_command`, `run_command`, `remote_skip_reason`, `write_report`, `result_status`, `valid_report_row`, `load_report` from `secure_gh.py`.
- Implement `parse_github_slug(url: str) -> tuple[str, str] | None`:
  - Handle SCP-style (`^(?:[^/@:]+@)?github\.com:([^/].+)$`, case-insensitive) and URL schemes (`https`, `http`, `ssh`, `git`) where `urlsplit(url).hostname` (lowercased) == `"github.com"`.
  - Strip leading/trailing `/`, strip trailing `.git` via `removesuffix(".git")`, split on `/`, require exactly 2 non-empty segments `(owner, repo)`.
- Implement `is_github_url(url: str) -> bool` as `parse_github_slug(url) is not None`.
- Implement `extract_github_remote(output: str) -> tuple[str, str, str] | None`: scan `(fetch)` lines in `git remote -v` output; return `(name, owner, repo)` for `"origin"` if present, else the first matching GitHub fetch remote, else `None`.
- Update `remote_skip_reason(output: str) -> str | None` to use `extract_github_remote(output)`.
- Update `secure_gh.py` to import these helpers from `repo_utils.py` with no behavioral changes.

- [ ] **Step 5: Run full test suite to verify GREEN**

Run: `uv run pytest -v`
Expected: PASS (all tests in `tests/test_repo_utils.py`, `tests/test_cli.py`, and `tests/test_wrapper.py` pass)

- [ ] **Step 6: Commit implementation**

```bash
git add repo_utils.py secure_gh.py
git commit -m "refactor: extract shared repo and GitHub remote utilities"
```

---

### Task 2: Audit Models & Local Folder Target Source (`audit/models.py`, `audit/sources.py`)

**Files:**
- Create: `audit/__init__.py` (strictly 0 bytes / empty)
- Create: `audit/models.py`
- Create: `audit/sources.py`
- Create: `tests/test_audit_sources.py`

**Interfaces:**
- Consumes (`repo_utils.py`): `repositories`, `run_command`, `extract_github_remote`, `remote_skip_reason`, `result_status`
- Produces (`audit/models.py`):
  - `RepoTarget` dataclass: `owner: str | None = None`, `name: str | None = None`, `local_path: Path | None = None`, `remote_name: str | None = None`, `skip_reason: str | None = None`, `discovery_error: str | None = None`
  - Properties on `RepoTarget`: `slug -> str | None`, `url -> str | None`, `identifier -> str`
  - `TargetSource(Protocol)`: `def discover(self) -> list[RepoTarget]: ...`
  - `ContentScanner(Protocol)`: `def scan(self, target: RepoTarget, timeout: float) -> dict: ...`
- Produces (`audit/sources.py`):
  - `LocalFolderSource(directory: Path, timeout: float, secure_history: dict[str, dict] | None = None)` with `discover(self) -> list[RepoTarget]`

- [ ] **Step 1: Write failing tests in `tests/test_audit_sources.py`**

```python
from pathlib import Path
import shutil
import subprocess

import pytest

from audit.models import RepoTarget
from audit.sources import LocalFolderSource


GIT = shutil.which("git")


def git(*args):
    return subprocess.run([GIT, *map(str, args)], check=True, capture_output=True, text=True)


def init_repo(root: Path, name: str, remote_url: str | None = "https://github.com/org/app.git") -> Path:
    repo = root / name
    git("init", repo)
    if remote_url:
        git("-C", repo, "remote", "add", "origin", remote_url)
    return repo


def test_repo_target_properties(tmp_path):
    local = RepoTarget(owner="org", name="app", local_path=tmp_path / "app", remote_name="origin")
    assert local.slug == "org/app"
    assert local.url == "https://github.com/org/app"
    assert local.identifier == str(tmp_path / "app")

    remote_only = RepoTarget(owner="org", name="app")
    assert remote_only.identifier == "org/app"


def test_local_folder_source_discovers_github_skips_non_github_and_reports_broken(tmp_path):
    good = init_repo(tmp_path, "a-good", "git@github.com:alice/demo.git")
    no_remote = init_repo(tmp_path, "b-local", remote_url=None)
    gitlab = init_repo(tmp_path, "c-gitlab", "https://gitlab.com/alice/demo.git")
    broken = tmp_path / "d-broken"
    broken.mkdir()
    (broken / ".git").write_text("gitdir: /nonexistent/path\n")

    targets = LocalFolderSource(tmp_path, timeout=10).discover()
    assert [t.local_path for t in targets] == [good, no_remote, gitlab, broken]
    assert targets[0].slug == "alice/demo"
    assert targets[0].remote_name == "origin"
    assert targets[0].skip_reason is None
    assert targets[1].skip_reason == "No remotes configured"
    assert targets[2].skip_reason == "No github.com remotes configured"
    assert targets[3].discovery_error is not None


def test_local_folder_source_uses_secure_report_to_skip_failed_and_skipped(tmp_path):
    ok_repo = init_repo(tmp_path, "a-ok", "https://github.com/alice/ok.git")
    skipped_repo = init_repo(tmp_path, "b-was-skipped", "https://github.com/alice/now-gh.git")
    failed_repo = init_repo(tmp_path, "c-failed", "https://github.com/alice/failed.git")
    unseen_repo = init_repo(tmp_path, "d-new", "https://github.com/alice/new.git")

    history = {
        str(ok_repo.resolve()): {"repository": str(ok_repo.resolve()), "returncode": 0, "status": "ok"},
        str(skipped_repo.resolve()): {
            "repository": str(skipped_repo.resolve()),
            "returncode": None,
            "status": "skipped",
            "reason": "No remotes configured",
        },
        str(failed_repo.resolve()): {
            "repository": str(failed_repo.resolve()),
            "returncode": 1,
            "status": "failed",
            "stage": "secure",
        },
    }

    targets = LocalFolderSource(tmp_path, timeout=10, secure_history=history).discover()
    by_name = {t.local_path.name: t for t in targets}

    assert by_name["a-ok"].slug == "alice/ok"
    assert by_name["a-ok"].skip_reason is None
    assert by_name["b-was-skipped"].skip_reason is not None
    assert "secure-gh report" in by_name["b-was-skipped"].skip_reason
    assert "No remotes configured" in by_name["b-was-skipped"].skip_reason
    assert by_name["c-failed"].skip_reason is not None
    assert "secure-gh report" in by_name["c-failed"].skip_reason
    assert "failed" in by_name["c-failed"].skip_reason
    assert by_name["d-new"].slug == "alice/new"
    assert by_name["d-new"].skip_reason is None
```

- [ ] **Step 2: Run tests to verify RED**

Run: `uv run pytest tests/test_audit_sources.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'audit'`)

- [ ] **Step 3: Commit failing tests**

```bash
git add tests/test_audit_sources.py
git commit -m "test: define audit target models and local folder discovery"
```

- [ ] **Step 4: Implement empty `audit/__init__.py`, `audit/models.py`, and `audit/sources.py`**

- Create `audit/__init__.py` as an empty 0-byte file.
- Implement `RepoTarget`, `TargetSource`, and `ContentScanner` in `audit/models.py`.
- Implement `LocalFolderSource` in `audit/sources.py`:
  - Check `secure_history.get(str(repo.resolve()))` first; when `result_status(entry) in {"skipped", "failed"}`, return a `RepoTarget(local_path=repo, skip_reason=...)` without invoking `git`.
  - Otherwise run `git remote -v` via `run_command`; on failure return `discovery_error`; if `extract_github_remote` returns `None`, return `skip_reason=remote_skip_reason(...)`; otherwise return `RepoTarget(owner=owner, name=name, local_path=repo, remote_name=remote_name)`.

- [ ] **Step 5: Run tests to verify GREEN**

Run: `uv run pytest tests/test_audit_sources.py -v`
Expected: PASS

- [ ] **Step 6: Commit implementation**

```bash
git add audit/__init__.py audit/models.py audit/sources.py
git commit -m "feat: add audit target models and local folder source"
```

---

### Task 3: Read-Only Multi-Branch Git Content Scanner (`audit/git_scan.py`)

**Files:**
- Create: `audit/git_scan.py`
- Create: `tests/test_git_scan.py`

**Interfaces:**
- Consumes (`repo_utils.py`, `audit/models.py`): `capture_command`, `RepoTarget`
- Produces (`audit/git_scan.py`):
  - `LONG_LINE_THRESHOLD = 1000`
  - `is_config_filename(path: str) -> bool`
  - `is_package_json(path: str) -> bool`
  - `LocalGitScanner` implementing `ContentScanner`:
    - `scan(self, target: RepoTarget, timeout: float) -> dict` returning:
      ```python
      {
          "branches_scanned": int,
          "long_config_lines": {"status": "ok" | "error", "findings": [...], "error": str | None},
          "package_json_node_init": {"status": "ok" | "error", "findings": [...], "error": str | None},
      }
      ```

- [ ] **Step 1: Write failing tests in `tests/test_git_scan.py`**

```python
from pathlib import Path
import shutil
import subprocess

import pytest

from audit.git_scan import LocalGitScanner, is_config_filename, is_package_json
from audit.models import RepoTarget


GIT = shutil.which("git")


def git(cwd: Path, *args):
    return subprocess.run(
        [GIT, *map(str, args)], cwd=cwd, check=True, capture_output=True, text=True,
    )


def commit_file(repo: Path, rel_path: str, content: str, message: str = "commit"):
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(repo, "add", rel_path)
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", message)


@pytest.mark.parametrize("path, expected", [
    ("vite.config.js", True),
    ("packages/web/tailwind.config.cjs", True),
    ("dir with spaces/eslint.config.mjs", True),
    (".config.js", False),
    ("app.config.", False),
    ("config.js", False),
    ("package.json", False),
])
def test_is_config_filename(path, expected):
    assert is_config_filename(path) is expected


def test_is_package_json():
    assert is_package_json("package.json") is True
    assert is_package_json("apps/web/package.json") is True
    assert is_package_json("my-package.json") is False


def test_scan_empty_repo_with_no_commits(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    git(repo, "init")
    result = LocalGitScanner().scan(RepoTarget(owner="o", name="r", local_path=repo), timeout=10)
    assert result["branches_scanned"] == 0
    assert result["long_config_lines"] == {"status": "ok", "findings": [], "error": None}
    assert result["package_json_node_init"] == {"status": "ok", "findings": [], "error": None}


def test_scan_multiple_branches_remote_refs_spaces_and_dirty_working_tree(tmp_path):
    repo = tmp_path / "app"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    # Exactly 1000 chars must NOT trigger; >1000 chars MUST trigger.
    commit_file(repo, "clean.config.js", "x" * 1000 + "\n")
    commit_file(repo, "package.json", '{"scripts": {"build": "tsc"}}\n')

    # Branch with suspicious long config line in path containing spaces & suspicious package.json
    git(repo, "checkout", "-b", "suspect")
    commit_file(repo, "sub dir/vite.config.ts", "ok\n" + ("a" * 1001) + "\n" + ("b" * 1200) + "\n")
    commit_file(repo, "nested/package.json", '{\n  "scripts": {"postinstall": "Node Init --silent"}\n}\n')

    # Create a remote-tracking ref and a symbolic refs/remotes/origin/HEAD pointing to it
    suspect_sha = git(repo, "rev-parse", "suspect").stdout.strip()
    git(repo, "update-ref", "refs/remotes/origin/suspect", suspect_sha)
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/suspect")

    # Switch back to main and dirty the working tree with untracked/modified content
    git(repo, "checkout", "main")
    (repo / "clean.config.js").write_text("dirty uncommitted edit\n")
    (repo / "untracked.txt").write_text("keep me\n")

    result = LocalGitScanner().scan(RepoTarget(owner="o", name="app", local_path=repo), timeout=10)

    # Working tree must remain completely untouched
    assert (repo / "clean.config.js").read_text() == "dirty uncommitted edit\n"
    assert (repo / "untracked.txt").read_text() == "keep me\n"
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"

    # 3 real branches: main, suspect, origin/suspect (origin/HEAD symbolic ref skipped)
    assert result["branches_scanned"] == 3
    assert result["long_config_lines"]["status"] == "ok"
    config_findings = result["long_config_lines"]["findings"]
    assert {(f["branch"], f["path"]) for f in config_findings} == {
        ("suspect", "sub dir/vite.config.ts"),
        ("origin/suspect", "sub dir/vite.config.ts"),
    }
    sample = config_findings[0]
    assert sample["max_line_length"] == 1200
    assert sample["long_line_count"] == 2
    assert sample["line_numbers"] == [2, 3]

    assert result["package_json_node_init"]["status"] == "ok"
    pkg_findings = result["package_json_node_init"]["findings"]
    assert {(f["branch"], f["path"]) for f in pkg_findings} == {
        ("suspect", "nested/package.json"),
        ("origin/suspect", "nested/package.json"),
    }
    assert pkg_findings[0]["matches"][0]["line"] == 2
    assert "Node Init" in pkg_findings[0]["matches"][0]["snippet"]


def test_scan_caps_line_numbers_and_snippet_length(tmp_path):
    repo = tmp_path / "capped"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit_file(repo, "app.config.js", "\n".join("z" * 1005 for _ in range(25)) + "\n")
    commit_file(repo, "package.json", '{"cmd": "node init ' + ("y" * 300) + '"}\n')

    result = LocalGitScanner().scan(RepoTarget(owner="o", name="r", local_path=repo), timeout=10)
    cfg = result["long_config_lines"]["findings"][0]
    assert cfg["long_line_count"] == 25
    assert len(cfg["line_numbers"]) == 20
    snippet = result["package_json_node_init"]["findings"][0]["matches"][0]["snippet"]
    assert len(snippet) <= 200
```

- [ ] **Step 2: Run tests to verify RED**

Run: `uv run pytest tests/test_git_scan.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'audit.git_scan'`)

- [ ] **Step 3: Commit failing tests**

```bash
git add tests/test_git_scan.py
git commit -m "test: define read-only multi-branch git content scanner"
```

- [ ] **Step 4: Implement `audit/git_scan.py`**

Implement `is_config_filename`, `is_package_json`, and `LocalGitScanner`:
- `is_config_filename(path: str) -> bool`: `fnmatch.fnmatchcase(Path(path).name, "?*.config.?*")`
- `is_package_json(path: str) -> bool`: `Path(path).name == "package.json"`
- Shorten ref names by stripping `refs/heads/` or `refs/remotes/`.
- Enumerate refs via `git for-each-ref --format=%(refname)%09%(objectname)%09%(symref) refs/heads refs/remotes`, skipping lines whose third tab-separated field (`symref`) is non-empty.
- List tree blobs per ref via `git ls-tree -r -z <ref>`, splitting on `\0`, parsing `<mode> <type> <sha>\t<path>` (keep only `type == "blob"`).
- Cache blob analyses by `<sha>` within a `scan()` call, reading each unique matching blob once via `git cat-file -p <sha>`.
- Line check for config files: lines with `len(line) > 1000`; store `max_line_length`, `long_line_count`, `line_numbers[:20]`.
- Line check for `package.json`: `"node init" in line.lower()`; store `{"line": idx, "snippet": line.strip()[:200]}`.
- On any git command failure/timeout, return error status and message on both check dicts while preserving `branches_scanned`.

- [ ] **Step 5: Run tests to verify GREEN**

Run: `uv run pytest tests/test_git_scan.py -v`
Expected: PASS

- [ ] **Step 6: Commit implementation**

```bash
git add audit/git_scan.py
git commit -m "feat: implement read-only multi-branch git content scanner"
```

---

### Task 4: GitHub API Audit Checks (`audit/github_checks.py`)

**Files:**
- Create: `audit/github_checks.py`
- Create: `tests/test_github_checks.py`

**Interfaces:**
- Consumes (`repo_utils.py`): `capture_command`
- Produces (`audit/github_checks.py`):
  - `parse_paginated_json_array(stdout: str) -> list[dict]`
  - `GitHubAuditClient`:
    - `check_force_pushes(self, owner: str, name: str, timeout: float, cwd: Path | None = None) -> dict`
    - `check_push_collaborators(self, owner: str, name: str, timeout: float, cwd: Path | None = None) -> dict`

- [ ] **Step 1: Write failing tests in `tests/test_github_checks.py`**

```python
import json
from pathlib import Path
import sys

import pytest

from audit.github_checks import GitHubAuditClient, parse_paginated_json_array


@pytest.fixture
def fake_gh_bin(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "gh"
    monkeypatch.setenv("PATH", str(bin_dir))
    return script


def write_fake_gh(script: Path, body: str):
    script.write_text(f"#!{sys.executable}\n{body}\n")
    script.chmod(0o755)


def test_parse_paginated_json_array_single_and_concatenated():
    assert parse_paginated_json_array("[]") == []
    assert parse_paginated_json_array("  ") == []
    assert parse_paginated_json_array('[{"a": 1}][{"b": 2}]') == [{"a": 1}, {"b": 2}]
    with pytest.raises(ValueError):
        parse_paginated_json_array('{"not": "a list"}')
    with pytest.raises(ValueError):
        parse_paginated_json_array("[broken")


def test_check_force_pushes_parses_paginated_events(fake_gh_bin):
    write_fake_gh(
        fake_gh_bin,
        "import json, sys\n"
        "assert sys.argv[1:] == ['api', '--paginate', 'repos/alice/app/activity?activity_type=force_push']\n"
        "p1 = [{'timestamp': '2026-12-20T10:00:00Z', 'actor': {'login': 'bob'}, 'ref': 'refs/heads/main', 'before': '111', 'after': '222', 'activity_type': 'force_push'}]\n"
        "p2 = [{'timestamp': '2026-12-21T10:00:00Z', 'actor': None, 'ref': 'refs/heads/dev', 'before': '333', 'after': '444', 'activity_type': 'force_push'}]\n"
        "print(json.dumps(p1) + json.dumps(p2))\n",
    )
    result = GitHubAuditClient().check_force_pushes("alice", "app", timeout=10)
    assert result["status"] == "ok"
    assert result["url"] == "https://github.com/alice/app/activity?activity_type=force_push"
    assert result["error"] is None
    assert len(result["events"]) == 2
    assert result["events"][0]["actor"] == "bob"
    assert result["events"][1]["actor"] is None


def test_check_push_collaborators_filters_permissions_and_excludes_personal_owner(fake_gh_bin):
    write_fake_gh(
        fake_gh_bin,
        "import json, sys\n"
        "assert sys.argv[1:] == ['api', '--paginate', 'repos/Alice/app/collaborators']\n"
        "data = [\n"
        "  {'login': 'alice', 'role_name': 'admin', 'permissions': {'admin': True, 'maintain': True, 'push': True, 'pull': True}},\n"
        "  {'login': 'bob', 'role_name': 'write', 'permissions': {'admin': False, 'maintain': False, 'push': True, 'pull': True}},\n"
        "  {'login': 'carol', 'role_name': 'maintain', 'permissions': {'admin': False, 'maintain': True, 'push': False, 'pull': True}},\n"
        "  {'login': 'dave', 'role_name': 'read', 'permissions': {'admin': False, 'maintain': False, 'push': False, 'pull': True}},\n"
        "]\n"
        "print(json.dumps(data))\n",
    )
    result = GitHubAuditClient().check_push_collaborators("Alice", "app", timeout=10)
    assert result["status"] == "ok"
    assert result["access_url"] == "https://github.com/Alice/app/settings/access"
    assert result["error"] is None
    assert [c["login"] for c in result["collaborators"]] == ["alice", "bob", "carol"]
    assert result["collaborators"][0]["is_repo_owner"] is True
    assert result["collaborators"][1]["is_repo_owner"] is False
    assert result["flagged_collaborators"] == ["bob", "carol"]


def test_check_push_collaborators_handles_api_error_and_invalid_json(fake_gh_bin):
    write_fake_gh(fake_gh_bin, "import sys; print('HTTP 403 Forbidden', file=sys.stderr); sys.exit(1)")
    err = GitHubAuditClient().check_push_collaborators("org", "app", timeout=10)
    assert err["status"] == "error"
    assert "403" in err["error"]
    assert err["collaborators"] == []
    assert err["flagged_collaborators"] == []

    write_fake_gh(fake_gh_bin, "print('not json')")
    bad = GitHubAuditClient().check_force_pushes("org", "app", timeout=10)
    assert bad["status"] == "error"
    assert bad["error"]
    assert bad["events"] == []
```

- [ ] **Step 2: Run tests to verify RED**

Run: `uv run pytest tests/test_github_checks.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'audit.github_checks'`)

- [ ] **Step 3: Commit failing tests**

```bash
git add tests/test_github_checks.py
git commit -m "test: define GitHub API force-push and collaborator audit checks"
```

- [ ] **Step 4: Implement `audit/github_checks.py`**

- `parse_paginated_json_array(stdout: str) -> list[dict]`: loop with `json.JSONDecoder().raw_decode` skipping whitespace; raise `ValueError` if any decoded value is not a `list`; return flattened items.
- Helper `_run_gh_api(endpoint, timeout, cwd)` using `capture_command(cwd or Path.cwd(), ["gh", "api", "--paginate", endpoint], timeout)` with OSError, timeout, non-zero exit, and JSON decode error handling.
- `check_force_pushes`: calls `repos/{owner}/{name}/activity?activity_type=force_push`, normalizes each event to `{timestamp, actor, ref, before, after}` (safely handling `actor: None`), returns `{status, url, events, error}`.
- `check_push_collaborators`: calls `repos/{owner}/{name}/collaborators`, keeps entries with any of `permissions.push`, `permissions.maintain`, `permissions.admin` truthy, normalizes each entry to `{login, role_name, permissions: {admin, maintain, push}, is_repo_owner}`, computes `flagged_collaborators = [c["login"] for c in collaborators if not c["is_repo_owner"]]`, returns `{status, access_url, collaborators, flagged_collaborators, error}`.

- [ ] **Step 5: Run tests to verify GREEN**

Run: `uv run pytest tests/test_github_checks.py -v`
Expected: PASS

- [ ] **Step 6: Commit implementation**

```bash
git add audit/github_checks.py
git commit -m "feat: implement GitHub force-push and collaborator audit checks"
```

---

### Task 5: Audit Runner & CLI (`audit/runner.py`, `audit_gh.py`)

**Files:**
- Create: `audit/runner.py`
- Create: `audit_gh.py`
- Create: `tests/test_audit_cli.py`

**Interfaces:**
- Consumes: `repo_utils` (`load_report`, `write_report`), `audit.models` (`RepoTarget`, `TargetSource`, `ContentScanner`), `audit.sources` (`LocalFolderSource`), `audit.git_scan` (`LocalGitScanner`), `audit.github_checks` (`GitHubAuditClient`)
- Produces (`audit/runner.py`):
  - `audit_target(target: RepoTarget, scanner: ContentScanner, github_client: GitHubAuditClient, timeout: float) -> dict`
  - `run_audit_batch(source: TargetSource, scanner: ContentScanner, github_client: GitHubAuditClient, report: Path, timeout: float) -> int`
  - `print_audit_summary(results: list[dict], report: Path) -> int`
- Produces (`audit_gh.py`):
  - `parse_args(argv: list[str] | None = None) -> argparse.Namespace`
  - `load_secure_history(directory: Path, secure_report: Path | None, no_secure_report: bool) -> dict[str, dict]`
  - `main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write failing tests in `tests/test_audit_cli.py`**

```python
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from audit.models import RepoTarget
from audit.runner import run_audit_batch


SCRIPT = Path(__file__).resolve().parents[1] / "audit_gh.py"
GIT = shutil.which("git")


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "repos"
    root.mkdir()
    return root


def git(cwd: Path, *args):
    return subprocess.run(
        [GIT, *map(str, args)], cwd=cwd, check=True, capture_output=True, text=True,
    )


def make_repo(root: Path, name: str, remote_url: str | None = "https://github.com/owner/app.git") -> Path:
    repo = root / name
    repo.mkdir()
    git(repo, "init", "-b", "main")
    if remote_url:
        git(repo, "remote", "add", "origin", remote_url)
    return repo


def commit_file(repo: Path, rel_path: str, content: str):
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(repo, "add", rel_path)
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "add")


@pytest.fixture
def fake_gh_env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").symlink_to(GIT)
    gh = bin_dir / "gh"
    gh.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "responses = json.loads(os.environ['GH_RESPONSES'])\n"
        "endpoint = sys.argv[-1]\n"
        "with open(os.environ['CALL_LOG'], 'a') as log:\n"
        "    log.write(endpoint + '\\n')\n"
        "entry = responses.get(endpoint, {'code': 0, 'stdout': '[]', 'stderr': ''})\n"
        "if entry.get('stdout'):\n"
        "    print(entry['stdout'])\n"
        "if entry.get('stderr'):\n"
        "    print(entry['stderr'], file=sys.stderr)\n"
        "sys.exit(entry.get('code', 0))\n"
    )
    gh.chmod(0o755)
    return {
        "PATH": str(bin_dir),
        "CALL_LOG": str(tmp_path / "calls.log"),
        "GH_RESPONSES": json.dumps({}),
    }


def run_audit(cwd: Path, env: dict, *args: str):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd, env=env, capture_output=True, text=True,
    )


def test_clean_audit_exits_zero_and_writes_report(workspace, fake_gh_env):
    repo = make_repo(workspace, "clean", "https://github.com/alice/clean.git")
    commit_file(repo, "vite.config.js", "export default {}\n")
    commit_file(repo, "package.json", '{"name": "clean"}\n')
    fake_gh_env["GH_RESPONSES"] = json.dumps({
        "repos/alice/clean/activity?activity_type=force_push": {"stdout": "[]"},
        "repos/alice/clean/collaborators": {
            "stdout": json.dumps([{"login": "alice", "role_name": "admin", "permissions": {"admin": True, "push": True}}]),
        },
    })
    res = run_audit(workspace, fake_gh_env)
    assert res.returncode == 0, res.stderr
    report = json.loads((workspace / "secure-gh-audit-report.json").read_text())
    assert len(report) == 1
    assert report[0]["status"] == "ok"
    assert report[0]["slug"] == "alice/clean"
    assert "0 flagged; 0 errors" in res.stdout


def test_flagged_audit_exits_one_and_prints_actionable_urls(workspace, fake_gh_env):
    repo = make_repo(workspace, "compromised", "https://github.com/alice/compromised.git")
    commit_file(repo, "next.config.js", "x" * 1005 + "\n")
    commit_file(repo, "package.json", '{"scripts": {"postinstall": "node init"}}\n')
    fake_gh_env["GH_RESPONSES"] = json.dumps({
        "repos/alice/compromised/activity?activity_type=force_push": {
            "stdout": json.dumps([{"timestamp": "2026-12-20T00:00:00Z", "actor": {"login": "eve"}, "ref": "refs/heads/main", "before": "a", "after": "b"}]),
        },
        "repos/alice/compromised/collaborators": {
            "stdout": json.dumps([{"login": "bob", "role_name": "write", "permissions": {"push": True}}]),
        },
    })
    res = run_audit(workspace, fake_gh_env)
    assert res.returncode == 1
    assert "https://github.com/alice/compromised/activity?activity_type=force_push" in res.stdout
    assert "https://github.com/alice/compromised/settings/access" in res.stdout
    assert "next.config.js" in res.stdout
    assert "package.json" in res.stdout
    assert "bob" in res.stdout
    report = json.loads((workspace / "secure-gh-audit-report.json").read_text())
    assert report[0]["status"] == "flagged"


def test_partial_api_error_preserves_other_checks_and_findings(workspace, fake_gh_env):
    repo = make_repo(workspace, "partial", "https://github.com/org/partial.git")
    commit_file(repo, "app.config.js", "x" * 1005 + "\n")
    fake_gh_env["GH_RESPONSES"] = json.dumps({
        "repos/org/partial/activity?activity_type=force_push": {"stdout": "[]"},
        "repos/org/partial/collaborators": {"code": 1, "stderr": "HTTP 403 Forbidden"},
    })
    res = run_audit(workspace, fake_gh_env)
    assert res.returncode == 1
    row = json.loads((workspace / "secure-gh-audit-report.json").read_text())[0]
    assert row["status"] == "error"
    assert row["checks"]["push_collaborators"]["status"] == "error"
    assert len(row["checks"]["long_config_lines"]["findings"]) == 1
    assert row["checks"]["force_pushes"]["status"] == "ok"


def test_auto_loads_secure_gh_report_and_supports_override_flags(workspace, fake_gh_env):
    ok_repo = make_repo(workspace, "a-ok", "https://github.com/alice/ok.git")
    bad_repo = make_repo(workspace, "b-bad", "https://github.com/alice/bad.git")
    (workspace / "secure-gh-report.json").write_text(json.dumps([
        {"repository": str(ok_repo.resolve()), "returncode": 0, "status": "ok"},
        {"repository": str(bad_repo.resolve()), "returncode": 1, "status": "failed", "stage": "secure"},
    ]))

    res = run_audit(workspace, fake_gh_env)
    assert res.returncode == 0, res.stderr
    calls = Path(fake_gh_env["CALL_LOG"]).read_text()
    assert "alice/ok" in calls
    assert "alice/bad" not in calls

    # --no-secure-report audits b-bad too
    Path(fake_gh_env["CALL_LOG"]).unlink()
    res2 = run_audit(workspace, fake_gh_env, "--no-secure-report")
    assert res2.returncode == 0, res2.stderr
    assert "alice/bad" in Path(fake_gh_env["CALL_LOG"]).read_text()


def test_invalid_secure_report_or_report_path_exits_two(workspace, fake_gh_env):
    make_repo(workspace, "repo")
    (workspace / "secure-gh-report.json").write_text("{bad json")
    res = run_audit(workspace, fake_gh_env)
    assert res.returncode == 2
    assert not Path(fake_gh_env["CALL_LOG"]).exists()

    res_missing = run_audit(workspace, fake_gh_env, "--secure-report", str(workspace / "missing.json"))
    assert res_missing.returncode == 2

    res_bad_out = run_audit(
        workspace, fake_gh_env, "--no-secure-report", "--report", str(workspace / "nope" / "out.json"),
    )
    assert res_bad_out.returncode == 2
    assert not Path(fake_gh_env["CALL_LOG"]).exists()


def test_runner_accepts_remote_only_target_source_and_custom_scanner(tmp_path):
    class FakeRemoteSource:
        def discover(self):
            return [RepoTarget(owner="org", name="remote-only", local_path=None)]

    class FakeRemoteScanner:
        def scan(self, target, timeout):
            return {
                "branches_scanned": 2,
                "long_config_lines": {"status": "ok", "findings": [], "error": None},
                "package_json_node_init": {"status": "ok", "findings": [], "error": None},
            }

    class FakeGitHubClient:
        def check_force_pushes(self, owner, name, timeout, cwd=None):
            return {"status": "ok", "url": f"https://github.com/{owner}/{name}/activity?activity_type=force_push", "events": [], "error": None}

        def check_push_collaborators(self, owner, name, timeout, cwd=None):
            return {"status": "ok", "access_url": f"https://github.com/{owner}/{name}/settings/access", "collaborators": [], "flagged_collaborators": [], "error": None}

    report = tmp_path / "out.json"
    code = run_audit_batch(FakeRemoteSource(), FakeRemoteScanner(), FakeGitHubClient(), report, timeout=10)
    assert code == 0
    rows = json.loads(report.read_text())
    assert rows[0]["repository"] == "org/remote-only"
    assert rows[0]["status"] == "ok"
```

- [ ] **Step 2: Run tests to verify RED**

Run: `uv run pytest tests/test_audit_cli.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'audit.runner'`)

- [ ] **Step 3: Commit failing tests**

```bash
git add tests/test_audit_cli.py
git commit -m "test: define audit runner and audit_gh CLI behavior"
```

- [ ] **Step 4: Implement `audit/runner.py` and `audit_gh.py`**

- In `audit/runner.py`:
  - `audit_target(...)`: handle `skip_reason` -> `status: "skipped"`, `discovery_error` -> `status: "error"`, else invoke `scanner.scan`, `github_client.check_force_pushes`, and `github_client.check_push_collaborators` independently. Compute `status`: `"error"` if any check has `status == "error"`, else `"flagged"` if any finding list (`events`, `long_config_lines.findings`, `package_json_node_init.findings`, `flagged_collaborators`) is non-empty, else `"ok"`. Use `target.identifier` for `"repository"`.
  - `run_audit_batch(...)`: write initial `[]` to `report`, iterate discovered targets, print concise per-repo progress line, append result, write updated report after each repo, call `print_audit_summary`.
  - `print_audit_summary(results, report)`: print summary counts (`processed`, `skipped`, `flagged`, `errors`), a **Findings** section (for every row with any findings—even if another check on that repo errored!) showing actionable details and URLs, an **Errors** section, and `Report: <resolved path>`; return `1` if any flagged or errored else `0`.
- In `audit_gh.py`:
  - `parse_args`: positional `directory` (default `Path.cwd()`), `--report` (default `Path("secure-gh-audit-report.json")`), `--secure-report` (optional `Path`), `--no-secure-report` (`store_true`), `--timeout` (positive finite float, default `120`). Reject mutually conflicting `--secure-report` + `--no-secure-report` via `parser.error`.
  - `load_secure_history(directory, secure_report, no_secure_report)`: if `no_secure_report`, return `{}`; if `secure_report` explicitly provided, require it to exist and load via `load_report` (raising `OSError`/`ValueError` if missing/invalid); else if `(directory / "secure-gh-report.json").exists()`, load via `load_report`; else return `{}`.
  - `main`: validate directory, load secure history (exit `2` on error), run `run_audit_batch` with `LocalFolderSource`, `LocalGitScanner`, `GitHubAuditClient` (exit `2` on report I/O error).

- [ ] **Step 5: Run tests to verify GREEN**

Run: `uv run pytest tests/test_audit_cli.py -v`
Expected: PASS

- [ ] **Step 6: Commit implementation**

```bash
git add audit/runner.py audit_gh.py
git commit -m "feat: add audit runner and audit_gh CLI"
```

---

### Task 6: Shell Wrappers (`audit_all.sh`, `audit_better_code_better_science.sh`) & `README.md`

**Files:**
- Create: `audit_all.sh` (executable)
- Create: `audit_better_code_better_science.sh` (executable)
- Modify: `tests/test_wrapper.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: `audit_gh.py` CLI (`audit_gh.py <target_dir> --report <target_dir>/secure-gh-audit-report.json "$@"`)

- [ ] **Step 1: Extend `tests/test_wrapper.py` with failing tests for the audit wrappers**

Add a parametrized test in `tests/test_wrapper.py` verifying `audit_all.sh` (`Dropbox/code`) and `audit_better_code_better_science.sh` (`Dropbox/Code/BetterCodeBetterScience`) forward exit codes (`0`, `1`, `2`) and extra options (e.g. `[]`, `["--no-secure-report", "--timeout", "30"]`) to:
```python
[
    "run", "--project", str(PROJECT), "python", str(PROJECT / "audit_gh.py"),
    str(target), "--report", str(target / "secure-gh-audit-report.json"),
    *options,
]
```

- [ ] **Step 2: Run tests to verify RED**

Run: `uv run pytest tests/test_wrapper.py -v`
Expected: FAIL (missing `audit_all.sh` and `audit_better_code_better_science.sh`)

- [ ] **Step 3: Commit failing tests**

```bash
git add tests/test_wrapper.py
git commit -m "test: cover audit_all and BetterCodeBetterScience audit wrappers"
```

- [ ] **Step 4: Create executable wrappers and update `README.md`**

- Create `audit_all.sh` and `audit_better_code_better_science.sh` (`chmod 0755`) mirroring `run_all.sh` and `run_better_code_better_science.sh` but invoking `audit_gh.py` and writing `secure-gh-audit-report.json`.
- Update `README.md` with a clear section documenting `audit_gh.py`, the four checks, automatic `secure-gh-report.json` integration (`--secure-report` / `--no-secure-report`), `audit_all.sh` and `audit_better_code_better_science.sh`, JSON report structure, and exit codes.

- [ ] **Step 5: Run the entire test suite and verify `audit/__init__.py` is empty**

Run: `uv run pytest -v && test ! -s audit/__init__.py`
Expected: All tests PASS and `audit/__init__.py` is 0 bytes.

- [ ] **Step 6: Commit implementation and docs**

```bash
git add audit_all.sh audit_better_code_better_science.sh README.md
git commit -m "feat: add audit shell wrappers and document audit workflow"
```
