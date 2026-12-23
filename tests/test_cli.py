import json
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "secure_gh.py"


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "repos"
    root.mkdir()
    return root


@pytest.fixture
def fake_gh(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    command = bin_dir / "gh"
    command.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "with open(os.environ['CALL_LOG'], 'a') as log:\n"
        "    log.write(json.dumps([str(pathlib.Path.cwd()), sys.argv[1:]]) + '\\n')\n"
        "print('command output')\n"
        "if pathlib.Path.cwd().name == 'a-fails':\n"
        "    print('permission denied', file=sys.stderr)\n"
        "    sys.exit(7)\n"
    )
    command.chmod(0o755)
    return {"PATH": str(bin_dir), "CALL_LOG": str(tmp_path / "calls")}


def make_repo(root, name, worktree=False):
    repo = root / name
    repo.mkdir()
    if worktree:
        (repo / ".git").write_text("gitdir: /some/worktree/metadata\n")
    else:
        (repo / ".git").mkdir()
    return repo


def run_cli(root, env, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=root, env=env, capture_output=True, text=True,
    )


def read_report(root):
    return json.loads((root / "secure-gh-report.json").read_text())


def test_runs_children_and_continues_after_failure(workspace, fake_gh):
    failing = make_repo(workspace, "a-fails")
    success = make_repo(workspace, "b repo", worktree=True)
    nested = workspace / "ordinary"
    nested.mkdir()
    make_repo(nested, "nested-repo")
    result = run_cli(workspace, fake_gh)
    assert result.returncode == 1, result.stderr
    calls = [json.loads(line) for line in Path(fake_gh["CALL_LOG"]).read_text().splitlines()]
    assert calls == [[str(failing), ["secure", "--yes"]], [str(success), ["secure", "--yes"]]]
    report = read_report(workspace)
    assert [row["returncode"] for row in report] == [7, 0]
    assert report[0]["repository"] == str(failing)
    assert "permission denied" in report[0]["stderr"]
    assert "command output" in report[1]["stdout"]
    assert "1 failed" in result.stdout


def test_success_with_explicit_directory_and_report(workspace, fake_gh, tmp_path):
    make_repo(workspace, "repo")
    report_path = tmp_path / "result.json"
    result = run_cli(tmp_path, fake_gh, str(workspace), "--report", str(report_path))
    assert result.returncode == 0, result.stderr
    assert json.loads(report_path.read_text())[0]["returncode"] == 0


def test_empty_directory(workspace, fake_gh):
    result = run_cli(workspace, fake_gh)
    assert result.returncode == 0, result.stderr
    assert read_report(workspace) == []
    assert not Path(fake_gh["CALL_LOG"]).exists()


def test_missing_gh_records_errors(workspace, fake_gh):
    make_repo(workspace, "one")
    make_repo(workspace, "two")
    fake_gh["PATH"] = str(workspace)
    result = run_cli(workspace, fake_gh)
    assert result.returncode == 1, result.stderr
    report = read_report(workspace)
    assert len(report) == 2
    assert all(row["returncode"] is None and row["stderr"] for row in report)


def test_invalid_directory(workspace, fake_gh):
    result = run_cli(workspace, fake_gh, str(workspace / "missing"))
    assert result.returncode == 2
    assert "not a directory" in result.stderr.lower()


def test_invalid_report_path_prevents_execution(workspace, fake_gh):
    make_repo(workspace, "repo")
    result = run_cli(workspace, fake_gh, "--report", str(workspace / "missing" / "report.json"))
    assert result.returncode == 2
    assert "report" in result.stderr.lower()
    assert not Path(fake_gh["CALL_LOG"]).exists()
