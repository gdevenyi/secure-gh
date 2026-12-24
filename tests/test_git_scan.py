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


def test_scan_empty_repo(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    git(repo, "init")
    result = LocalGitScanner().scan(RepoTarget(owner="o", name="r", local_path=repo), timeout=10)
    assert result["branches_scanned"] == 0
    assert result["long_config_lines"] == {"status": "ok", "findings": [], "error": None}
    assert result["package_json_node_init"] == {"status": "ok", "findings": [], "error": None}


def test_scan_branches_remote_refs_and_dirty_tree(tmp_path):
    repo = tmp_path / "app"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit_file(repo, "clean.config.js", "x" * 1000 + "\n")
    commit_file(repo, "package.json", '{"scripts": {"build": "tsc"}}\n')

    git(repo, "checkout", "-b", "suspect")
    commit_file(repo, "sub dir/vite.config.ts", "ok\n" + ("a" * 1001) + "\n" + ("b" * 1200) + "\n")
    commit_file(repo, "nested/package.json", '{\n  "scripts": {"postinstall": "Node Init --silent"}\n}\n')

    suspect_sha = git(repo, "rev-parse", "suspect").stdout.strip()
    git(repo, "update-ref", "refs/remotes/origin/suspect", suspect_sha)
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/suspect")

    git(repo, "checkout", "main")
    (repo / "clean.config.js").write_text("dirty uncommitted edit\n")
    (repo / "untracked.txt").write_text("keep me\n")

    result = LocalGitScanner().scan(RepoTarget(owner="o", name="app", local_path=repo), timeout=10)

    assert (repo / "clean.config.js").read_text() == "dirty uncommitted edit\n"
    assert (repo / "untracked.txt").read_text() == "keep me\n"
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"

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


def test_scan_caps_line_numbers_and_snippets(tmp_path):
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


def test_scan_ignores_non_newline_separators(tmp_path):
    repo = tmp_path / "seps"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    # \x0c (form feed) and \u2028 (Unicode line separator) must not break a single line.
    line1 = "a" * 750 + "\x0c" + "b" * 750
    line2 = "c" * 750 + "\u2028" + "d" * 750
    commit_file(repo, "vite.config.js", f"{line1}\n{line2}\n")

    result = LocalGitScanner().scan(RepoTarget(owner="o", name="r", local_path=repo), timeout=10)
    findings = result["long_config_lines"]["findings"]
    assert len(findings) == 1
    assert findings[0]["long_line_count"] == 2
    assert findings[0]["line_numbers"] == [1, 2]
    assert findings[0]["max_line_length"] == 1501
