# secure-gh

CLI utilities for hardening and auditing collections of local GitHub repositories.

- **`secure_gh.py`** — Runs `gh secure --yes` across immediate child Git repositories hosted on `github.com`, with timeouts, JSON reporting, and resume support.
- **`audit_gh.py`** — Runs a read-only compromise and push-access audit across immediate child GitHub repositories without modifying working trees, Git refs, or GitHub settings.

**USE AT YOUR OWN RISK** - I have tested them on my own system but can't guarantee safety elsewhere. I would suggest reading the code yourself before using.  

## Prerequisites

- Python 3.11+
- [`uv`](https://docs.astral.sh/uv/)
- `git`
- Authenticated [GitHub CLI (`gh`)](https://cli.github.com/)
- The [`gh secure`](https://blog.github.com/security/secure-your-repository-in-two-minutes-gh-secure/) extension (required for `secure_gh.py`; `audit_gh.py` uses `gh api` directly)

## Installation

```sh
git clone <repo-url>
cd secure-gh
uv sync
```

## Securing Repositories (`secure_gh.py`)

Runs `gh secure --yes` sequentially in every immediate child directory containing
a `.git` directory or file (including Git worktrees). It does not recurse into
nested subdirectories.

### Usage

Scan the current directory (or pass a target directory):

```sh
uv run python secure_gh.py /path/to/repos
```

Or run from another directory using `--project`:

```sh
uv run --project /path/to/secure-gh python /path/to/secure-gh/secure_gh.py /path/to/repos
```

### Options

- `directory` — Optional directory containing child repositories (default: current working directory).
- `--report PATH` — JSON report output path (default: `secure-gh-report.json` in the current working directory; parent directory must exist).
- `--skip-processed` — Resume using an existing report: skip repositories previously recorded as `ok` or `skipped`, retry failures (including timeouts), and process new repositories.
- `--timeout SECONDS` — Maximum execution time per command in seconds (default: `120`).

Example with options:

```sh
uv run python secure_gh.py /path/to/repos --report /path/to/secure-gh-report.json --timeout 60 --skip-processed
```

### Behavior & Reporting

- **Remote filtering:** Before running `gh secure`, each repository is checked with `git remote -v`. Repositories with no remotes or no `github.com` fetch remote (e.g., Bitbucket, GitLab, local paths, or GitHub Enterprise hosts) are recorded as `skipped` and do not count as failures.
- **Timeouts & isolation:** Commands run non-interactively (`stdin` closed). On timeout, the command's process group is terminated, captured output and a failure reason are saved, and processing continues. A timed-out command may have made partial changes before termination.
- **Incremental JSON report:** Updated after each repository with absolute path, exit code, `stdout`, `stderr`, `status` (`ok`, `failed`, or `skipped`), and `stage` (`remote-check` or `secure`). With `--skip-processed`, existing records are preserved; an invalid report stops execution without overwriting it.

### Exit Codes (`secure_gh.py`)

- `0` — Success (including empty directories or all repositories skipped)
- `1` — One or more command failures or timeouts
- `2` — Invalid arguments, unreadable directory, or report I/O error

## Compromise & Access Audit (`audit_gh.py`)

Runs a read-only audit across immediate child GitHub repositories to check for
common compromise indicators and unexpected push access:

1. **Force-push activity:** Queries `gh api --paginate repos/<owner>/<repo>/activity?activity_type=force_push` and prints a link to `<repo>/activity?activity_type=force_push`.
2. **Long `*.config.*` lines across every branch:** Inspects all local and remote-tracking branches read-only via Git object commands (`git for-each-ref`, `git ls-tree`, `git cat-file`)—never modifying your working tree—and flags any `*.config.*` file anywhere in the repository with a line longer than 1,000 characters.
3. **`package.json` `"node init"` across every branch:** Searches every `package.json` across all local and remote-tracking branches for `"node init"` (case-insensitive).
4. **Push-access collaborators (read-only):** Queries `gh api --paginate repos/<owner>/<repo>/collaborators`, records all collaborators with `push`, `maintain`, or `admin` access, flags non-owner collaborators for manual review, and prints a link to `<repo>/settings/access`.

### Usage

```sh
uv run python audit_gh.py /path/to/repos
```

Or specify custom report and timeout options:

```sh
uv run python audit_gh.py /path/to/repos \
  --report /path/to/secure-gh-audit-report.json \
  --timeout 60
```

### Options

- `directory` — Optional directory containing child repositories (default: current working directory).
- `--report PATH` — JSON audit report path (default: `secure-gh-audit-report.json`).
- `--secure-report PATH` — Path to an existing `secure-gh-report.json` used to skip repositories previously marked `skipped` or `failed`. If omitted, `<directory>/secure-gh-report.json` is loaded automatically when present.
- `--no-secure-report` — Ignore `<directory>/secure-gh-report.json` even if present and audit all discovered repositories.
- `--timeout SECONDS` — Maximum execution time per command in seconds (default: `120`).

### Behavior & Reporting

- **Reusing `secure-gh-report.json`:** When a `secure-gh-report.json` is loaded, repositories recorded as `skipped` or `failed` there are skipped automatically without running Git or GitHub API checks. Repositories recorded as `ok` and newly added repositories not present in the report are audited normally. `audit_gh.py` refuses to overwrite a loaded `secure-gh-report.json` with `--report`.
- **Multiple remotes:** When a repository has multiple `github.com` fetch remotes, `origin` is preferred; otherwise the first `github.com` fetch remote is used.
- **Fault isolation:** If one check fails (for example, HTTP `403` on `/collaborators`), remaining checks still run and their findings are preserved in both the terminal summary and the JSON report.

### Exit Codes (`audit_gh.py`)

- `0` — Clean audit (no findings and no check errors)
- `1` — One or more repositories flagged and/or one or more check errors
- `2` — Invalid arguments, unreadable directory, invalid/unreadable `secure-gh-report.json`, or report I/O error

## Development & Tests

Run the test suite with:

```sh
uv run pytest
```

Tests use fake `gh` executables and temporary Git repositories; they make no network requests and do not modify real GitHub repositories.

## Acknowledgments & References

- GitHub Security Blog: [Secure your repository in two minutes with `gh secure`](https://blog.github.com/security/secure-your-repository-in-two-minutes-gh-secure/)
- Repository compromise audit checklist inspired by posts from [@nykdotdev](https://x.com/nykdotdev/status/2135803023020708249) and [@tapasadhikary](https://x.com/tapasadhikary/status/2135690127372390686)
