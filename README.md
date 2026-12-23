# secure-gh

Run `gh secure --yes` sequentially in every immediate child directory with a
`.git` file or directory (including Git worktrees). Does not recurse into
grandchildren. Requires `gh` and its `secure` command to be installed and
authenticated as needed.

Before running `gh secure`, the script checks `git remote`. Repositories with no
configured remotes are skipped, printed with a reason, and recorded as `skipped`
in the report; they do not count as failures. Any remote name is accepted.
A failed remote check is recorded as a failure, and processing continues.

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
The report is overwritten at startup and updated after each completed command.
Its parent directory must already exist. If the report cannot be written,
processing stops.

Exit codes: `0` for success (including no repositories), `1` for any command
failure, and `2` for an invalid directory or report I/O error.

Run the tests with:

```sh
uv run pytest
```

Tests use a fake `gh` executable and do not modify GitHub repositories.
