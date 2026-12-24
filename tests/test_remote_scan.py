import base64
import json
from pathlib import Path
import sys

import pytest

from audit.models import RepoTarget
from audit.remote_scan import GitHubApiScanner


@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "gh"
    log_path = tmp_path / "calls.log"
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("CALL_LOG", str(log_path))
    return script, log_path


def write_fake_gh(script: Path, responses: dict[str, dict]):
    payload = json.dumps(responses)
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"responses = json.loads({payload!r})\n"
        "endpoint = sys.argv[-1]\n"
        "with open(os.environ['CALL_LOG'], 'a') as f:\n"
        "    f.write(endpoint + '\\n')\n"
        "entry = responses.get(endpoint)\n"
        "if entry is None:\n"
        "    print(f'unexpected endpoint: {endpoint}', file=sys.stderr)\n"
        "    sys.exit(1)\n"
        "if 'stdout' in entry:\n"
        "    print(entry['stdout'])\n"
        "if 'stderr' in entry:\n"
        "    print(entry['stderr'], file=sys.stderr)\n"
        "sys.exit(entry.get('code', 0))\n"
    )
    script.chmod(0o755)


def b64(text: str) -> str:
    raw = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return raw[:20] + "\n" + raw[20:]


def test_remote_scan_empty_repo(fake_gh):
    script, _ = fake_gh
    write_fake_gh(script, {"repos/alice/empty/branches?per_page=100": {"stdout": "[]"}})
    result = GitHubApiScanner().scan(RepoTarget(owner="alice", name="empty"), timeout=10)
    assert result["branches_scanned"] == 0
    assert result["long_config_lines"] == {"status": "ok", "findings": [], "error": None}
    assert result["package_json_node_init"] == {"status": "ok", "findings": [], "error": None}


def test_remote_scan_branches_deduplicates_trees_and_blobs(fake_gh):
    script, log_path = fake_gh
    bad_cfg = "ok\n" + ("a" * 750) + "\x0c" + ("b" * 750) + "\n"
    bad_pkg = '{\n  "scripts": {"postinstall": "Node Init"}\n}\n'
    clean_cfg = "x" * 1000 + "\n"

    write_fake_gh(
        script,
        {
            "repos/alice/app/branches?per_page=100": {
                "stdout": json.dumps([
                    {"name": "main", "commit": {"sha": "c1"}},
                    {"name": "release", "commit": {"sha": "c1"}},
                    {"name": "dev", "commit": {"sha": "c2"}},
                ]),
            },
            "repos/alice/app/git/trees/c1?recursive=1": {
                "stdout": json.dumps({
                    "truncated": False,
                    "tree": [
                        {"path": "vite.config.js", "type": "blob", "sha": "b_clean"},
                        {"path": "README.md", "type": "blob", "sha": "b_readme"},
                    ],
                }),
            },
            "repos/alice/app/git/trees/c2?recursive=1": {
                "stdout": json.dumps({
                    "truncated": False,
                    "tree": [
                        {"path": "vite.config.js", "type": "blob", "sha": "b_clean"},
                        {"path": "sub/eslint.config.mjs", "type": "blob", "sha": "b_bad_cfg"},
                        {"path": "packages/a/package.json", "type": "blob", "sha": "b_bad_pkg"},
                    ],
                }),
            },
            "repos/alice/app/git/blobs/b_clean": {
                "stdout": json.dumps({"encoding": "base64", "content": b64(clean_cfg)}),
            },
            "repos/alice/app/git/blobs/b_bad_cfg": {
                "stdout": json.dumps({"encoding": "base64", "content": b64(bad_cfg)}),
            },
            "repos/alice/app/git/blobs/b_bad_pkg": {
                "stdout": json.dumps({"encoding": "base64", "content": b64(bad_pkg)}),
            },
        },
    )

    result = GitHubApiScanner().scan(RepoTarget(owner="alice", name="app"), timeout=10)
    assert result["branches_scanned"] == 3
    assert result["long_config_lines"]["status"] == "ok"
    assert len(result["long_config_lines"]["findings"]) == 1
    hit = result["long_config_lines"]["findings"][0]
    assert hit["branch"] == "dev"
    assert hit["path"] == "sub/eslint.config.mjs"
    assert hit["max_line_length"] == 1501
    assert hit["line_numbers"] == [2]

    assert result["package_json_node_init"]["status"] == "ok"
    pkg_hit = result["package_json_node_init"]["findings"][0]
    assert pkg_hit["branch"] == "dev"
    assert pkg_hit["path"] == "packages/a/package.json"
    assert pkg_hit["matches"][0]["line"] == 2

    calls = log_path.read_text().splitlines()
    # Tree c1 fetched once for main+release; blob b_clean fetched once across all branches; README.md never fetched
    assert calls.count("repos/alice/app/git/trees/c1?recursive=1") == 1
    assert calls.count("repos/alice/app/git/blobs/b_clean") == 1
    assert not any("b_readme" in c for c in calls)


def test_remote_scan_reports_truncated_tree_as_error(fake_gh):
    script, _ = fake_gh
    write_fake_gh(
        script,
        {
            "repos/alice/huge/branches?per_page=100": {
                "stdout": json.dumps([{"name": "main", "commit": {"sha": "c1"}}]),
            },
            "repos/alice/huge/git/trees/c1?recursive=1": {
                "stdout": json.dumps({"truncated": True, "tree": []}),
            },
        },
    )
    result = GitHubApiScanner().scan(RepoTarget(owner="alice", name="huge"), timeout=10)
    assert result["long_config_lines"]["status"] == "error"
    assert "truncated" in result["long_config_lines"]["error"].lower()
    assert result["package_json_node_init"]["status"] == "error"


def test_remote_scan_preserves_partial_findings_and_validates_payloads(fake_gh):
    script, _ = fake_gh
    bad_cfg = b64("x" * 1005 + "\n")
    write_fake_gh(
        script,
        {
            "repos/alice/partial/branches?per_page=100": {
                "stdout": json.dumps([
                    {"name": "main", "commit": {"sha": "aaaa"}},
                    {"name": "huge", "commit": {"sha": "bbbb"}},
                ]),
            },
            "repos/alice/partial/git/trees/aaaa?recursive=1": {
                "stdout": json.dumps({
                    "truncated": False,
                    "tree": [{"path": "vite.config.js", "type": "blob", "sha": "1111"}],
                }),
            },
            "repos/alice/partial/git/blobs/1111": {
                "stdout": json.dumps({"encoding": "base64", "content": bad_cfg}),
            },
            "repos/alice/partial/git/trees/bbbb?recursive=1": {
                "stdout": json.dumps({"truncated": True, "tree": []}),
            },
        },
    )
    res = GitHubApiScanner().scan(RepoTarget(owner="alice", name="partial"), timeout=10)
    assert res["long_config_lines"]["status"] == "error"
    assert len(res["long_config_lines"]["findings"]) == 1
    assert res["long_config_lines"]["findings"][0]["path"] == "vite.config.js"

    # Non-base64 content and missing tree list must error, not silently pass
    write_fake_gh(
        script,
        {
            "repos/alice/badblob/branches?per_page=100": {
                "stdout": json.dumps([{"name": "main", "commit": {"sha": "aaaa"}}]),
            },
            "repos/alice/badblob/git/trees/aaaa?recursive=1": {
                "stdout": json.dumps({
                    "truncated": False,
                    "tree": [{"path": "vite.config.js", "type": "blob", "sha": "1111"}],
                }),
            },
            "repos/alice/badblob/git/blobs/1111": {
                "stdout": json.dumps({"encoding": "base64", "content": "!!!not-base64!!!"}),
            },
        },
    )
    bad_res = GitHubApiScanner().scan(RepoTarget(owner="alice", name="badblob"), timeout=10)
    assert bad_res["long_config_lines"]["status"] == "error"
