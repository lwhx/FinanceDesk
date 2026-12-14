from pathlib import Path
import subprocess

import pytest

from scripts.release_plan import plan_release

VERSION = "0.1.0"
MAIN = "refs/heads/main"


@pytest.mark.parametrize(("event", "ref", "requested", "tag", "versioned"), [
    ("push", MAIN, "", "latest", "false"),
    ("push", "refs/tags/v0.1.0", "", "v0.1.0", "true"),
    ("workflow_dispatch", MAIN, "latest", "latest", "false"),
    ("workflow_dispatch", MAIN, "v0.1.0", "v0.1.0", "true"),
])
def test_valid_publication(event, ref, requested, tag, versioned):
    assert plan_release(event, ref, requested, VERSION, VERSION) == {
        "target_tag": tag, "versioned": versioned, "source_version": VERSION}


@pytest.mark.parametrize(("event", "ref", "requested", "backend", "frontend"), [
    ("push", "refs/heads/feat/demo", "", VERSION, VERSION),
    ("pull_request", MAIN, "", VERSION, VERSION),
    ("push", "refs/tags/v9.9.9", "", VERSION, VERSION),
    ("push", "refs/tags/latest", "", VERSION, VERSION),
    ("workflow_dispatch", "refs/heads/feat/demo", "latest", VERSION, VERSION),
    ("workflow_dispatch", "refs/tags/v0.1.0", "v0.1.0", VERSION, VERSION),
    ("workflow_dispatch", MAIN, "v9.9.9", VERSION, VERSION),
    ("workflow_dispatch", MAIN, "latest\nother=1", VERSION, VERSION),
    ("workflow_dispatch", MAIN, "", VERSION, VERSION),
    ("push", MAIN, "", VERSION, "0.2.0"),
    ("push", MAIN, "", "0.01.0", "0.01.0"),
])
def test_reject_invalid_publication(event, ref, requested, backend, frontend):
    with pytest.raises(ValueError):
        plan_release(event, ref, requested, backend, frontend)


def test_tag_ensure_is_idempotent_and_refuses_overwrite(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts/release_tag.sh"
    remote = tmp_path / "remote.git"
    local = tmp_path / "local"
    local.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=local, text=True).strip()

    def guard(mode, tag, commit):
        return subprocess.run(["bash", str(script), mode, tag, commit],
                              cwd=local, capture_output=True, text=True)

    git("init", "--bare", str(remote))
    git("init")
    git("config", "user.email", "ci@example.invalid")
    git("config", "user.name", "CI")
    git("remote", "add", "origin", str(remote))
    git("commit", "--allow-empty", "-m", "first")
    first = git("rev-parse", "HEAD")
    assert guard("check", "v0.1.0", first).returncode == 0
    assert git("ls-remote", "--tags", "origin") == ""
    assert guard("ensure", "v0.1.0", first).returncode == 0
    assert guard("ensure", "v0.1.0", first).returncode == 0
    git("tag", "-a", "v0.2.0", "-m", "annotated", first)
    git("push", "origin", "refs/tags/v0.2.0")
    assert guard("check", "v0.2.0", first).returncode == 0
    git("commit", "--allow-empty", "-m", "second")
    second = git("rev-parse", "HEAD")
    assert guard("check", "v0.2.0", second).returncode != 0
    assert guard("ensure", "v0.1.0", second).returncode != 0
    assert git("ls-remote", "origin", "refs/tags/v0.1.0").split()[0] == first
