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


def test_parse_paginated_json_array():
    assert parse_paginated_json_array("[]") == []
    assert parse_paginated_json_array("  ") == []
    assert parse_paginated_json_array('[{"a": 1}][{"b": 2}]') == [{"a": 1}, {"b": 2}]
    with pytest.raises(ValueError):
        parse_paginated_json_array('{"not": "a list"}')
    with pytest.raises(ValueError):
        parse_paginated_json_array("[broken")


def test_force_pushes_paginated(fake_gh_bin):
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


def test_push_collaborators_filters_and_excludes_owner(fake_gh_bin):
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


def test_github_checks_api_error_and_invalid_json(fake_gh_bin):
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
