import json
from pathlib import Path
import subprocess
import sys

import pytest


PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def wrapper_environment(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "pathlib.Path(os.environ['CALL_LOG']).write_text(json.dumps(sys.argv[1:]))\n"
        "sys.exit(int(os.environ['RESULT_CODE']))\n"
    )
    fake_uv.chmod(0o755)
    return {
        "PATH": str(bin_dir) + ":/usr/bin:/bin",
        "HOME": str(tmp_path / "home with spaces"),
        "CALL_LOG": str(tmp_path / "calls.json"),
    }


@pytest.mark.parametrize("exit_code", [0, 1, 2])
@pytest.mark.parametrize("options", [[], ["--skip-processed", "--timeout", "30"]])
@pytest.mark.parametrize("wrapper, relative_target", [
    ("run_all.sh", "Dropbox/code"),
    ("run_better_code_better_science.sh", "Dropbox/Code/BetterCodeBetterScience"),
])
def test_wrapper_targets_code_from_any_directory(
    tmp_path, wrapper_environment, exit_code, wrapper, relative_target, options,
):
    env = {**wrapper_environment, "RESULT_CODE": str(exit_code)}
    result = subprocess.run(
        ["/bin/sh", str(PROJECT / wrapper), *options],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert Path(env["CALL_LOG"]).exists(), result.stderr
    target = Path(env["HOME"]) / relative_target
    assert json.loads(Path(env["CALL_LOG"]).read_text()) == [
        "run", "--project", str(PROJECT), "python", str(PROJECT / "secure_gh.py"),
        str(target), "--report", str(target / "secure-gh-report.json"),
        *options,
    ]
    assert result.returncode == exit_code


@pytest.mark.parametrize("exit_code", [0, 1, 2])
@pytest.mark.parametrize("options", [[], ["--no-secure-report", "--timeout", "30"]])
@pytest.mark.parametrize("wrapper, relative_target", [
    ("audit_all.sh", "Dropbox/code"),
    ("audit_better_code_better_science.sh", "Dropbox/Code/BetterCodeBetterScience"),
])
def test_audit_wrapper_targets_code(
    tmp_path, wrapper_environment, exit_code, wrapper, relative_target, options,
):
    env = {**wrapper_environment, "RESULT_CODE": str(exit_code)}
    result = subprocess.run(
        ["/bin/sh", str(PROJECT / wrapper), *options],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert Path(env["CALL_LOG"]).exists(), result.stderr
    target = Path(env["HOME"]) / relative_target
    assert json.loads(Path(env["CALL_LOG"]).read_text()) == [
        "run", "--project", str(PROJECT), "python", str(PROJECT / "audit_gh.py"),
        str(target), "--report", str(target / "secure-gh-audit-report.json"),
        *options,
    ]
    assert result.returncode == exit_code
