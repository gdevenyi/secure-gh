# secure-gh

Run `gh secure --yes` sequentially in every immediate child directory with a
`.git` file or directory (including Git worktrees). Does not recurse into
grandchildren. Requires `gh` and its `secure` command to be installed and
authenticated as needed.

Before running `gh secure`, the script checks `git remote -v`. Repositories with no
configured remotes, or no fetch remote hosted on `github.com`, are skipped,
printed with a reason, and recorded as `skipped` in the report; they do not count
as failures. Any remote name is accepted. Bitbucket, GitLab, local remotes, and
GitHub Enterprise hosts are skipped.
A failed remote check is recorded as a failure, and processing continues.

Each command has a 120-second timeout. On timeout, its process group is killed,
captured output and a failure reason are saved, and processing continues.
Commands receive no interactive input. To change the limit, invoke Python directly:

```sh
uv run python secure_gh.py .. --timeout 60
```

A timed-out command may have made partial changes before it was stopped.

To scan `~/Dropbox/code` from any working directory, run:

```sh
~/Dropbox/code/secure-gh/run_all.sh
```

This wrapper uses `uv` and saves the report to
`~/Dropbox/code/secure-gh-report.json`. It preserves the Python script's exit code.

To scan immediate child repositories within `~/Dropbox/Code/BetterCodeBetterScience`, run:

```sh
~/Dropbox/code/secure-gh/run_better_code_better_science.sh
```

This wrapper saves `secure-gh-report.json` inside `BetterCodeBetterScience` and
uses the same remote checks and exit codes.

To resume using the existing report, add `--skip-processed`:

```sh
~/Dropbox/code/secure-gh/run_all.sh --skip-processed
~/Dropbox/code/secure-gh/run_better_code_better_science.sh --skip-processed
```

Repositories previously marked successful or skipped are not checked or run again.
Failures (including timeouts) are retried, and new repositories are processed.
Results are matched by absolute repository path. Existing records are preserved,
including records outside the current target directory; retried results replace
their previous entries. Successful entries from the original report format are
also recognized. A missing report starts a fresh run; an invalid report stops the
run without overwriting it. Use the same `--report` path when resuming a custom report.

Omit `--skip-processed` to rerun everything, including repositories whose remotes
have changed since they were skipped. Both wrappers forward options such as
`--timeout 60` and `--report /path/to/results.json` to the Python script.

From `/Users/poldrack/Dropbox/code`, run:

```sh
uv run --project secure-gh python secure-gh/secure_gh.py
```

Or, from this project's directory, scan its parent:

```sh
uv run python secure_gh.py ..
```

An optional directory argument defaults to the current working directory.
Use `--report /path/to/results.json` to select the report location; the default
is `secure-gh-report.json` in the current working directory.

The script prints progress and a failure summary, continues after failed
commands, and records each repository's absolute path, exit code, stdout, and
stderr in the JSON report, along with `status` and `stage` (`remote-check` or
`secure`). A null exit code indicates a skipped repository or a command that
could not be started; `status` distinguishes these cases.
Command output is captured in the report rather than streamed.
Without `--skip-processed`, the report is overwritten at startup. With it, existing
records are loaded first. The report is updated after each completed repository.
Its parent directory must already exist. If the report cannot be written,
processing stops.

Exit codes: `0` for success (including no repositories), `1` for any command
failure, and `2` for an invalid directory or report I/O error.

## Compromise Audit (`audit_gh.py`)

Run a read-only compromise and access audit across immediate child GitHub
repositories without mutating working trees, Git refs, or GitHub settings. For
each eligible repository, `audit_gh.py` runs four checks:

1. **Force-push activity:** Queries GitHub via
   `gh api --paginate repos/<owner>/<repo>/activity?activity_type=force_push`
   and links to `<repo>/activity?activity_type=force_push`.
2. **Long `*.config.*` lines across every branch:** Inspects every local and
   remote-tracking branch via read-only Git object commands (never touching your
   working tree) and flags any `*.config.*` file anywhere in the repo with a line
   longer than 1,000 characters.
3. **`package.json` `"node init"` across every branch:** Searches every
   `package.json` across all local and remote-tracking branches for `"node init"`
   (case-insensitive).
4. **Push-access collaborators (read-only):** Queries
   `gh api --paginate repos/<owner>/<repo>/collaborators`, records all
   collaborators with `push`, `maintain`, or `admin` permissions, flags non-owner
   push collaborators for manual review, and links to `<repo>/settings/access`.

To audit `~/Dropbox/code` or `~/Dropbox/Code/BetterCodeBetterScience` from any
working directory:

```sh
~/Dropbox/code/secure-gh/audit_all.sh
~/Dropbox/code/secure-gh/audit_better_code_better_science.sh
```

Or invoke `audit_gh.py` directly:

```sh
uv run python audit_gh.py .. --report /path/to/secure-gh-audit-report.json
```

If `<directory>/secure-gh-report.json` exists, `audit_gh.py` automatically loads
it and skips repositories previously marked `skipped` or `failed` there while
still auditing `ok` repositories and any newly cloned repositories not in the
report. Use `--secure-report /path/to/secure-gh-report.json` to pick a different
file or `--no-secure-report` to ignore it. Both wrappers forward extra options
such as `--no-secure-report` and `--timeout 60`.

The audit report defaults to `secure-gh-audit-report.json` (or inside the target
directory when using the wrappers) and is updated after each repository.

Exit codes for `audit_gh.py`: `0` when completely clean (no findings and no
errors), `1` when one or more repositories are flagged or any check errors, and
`2` for invalid arguments, an invalid/unreadable `secure-gh-report.json`, or a
report I/O error.

Run the tests with:

```sh
uv run pytest
```

Tests use a fake `gh` executable and do not modify GitHub repositories.
