#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
target_dir="$HOME/Dropbox/Code/BetterCodeBetterScience"

exec uv run --project "$script_dir" python "$script_dir/audit_gh.py" \
    "$target_dir" --report "$target_dir/secure-gh-audit-report.json" "$@"
