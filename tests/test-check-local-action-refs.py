"""Tests for scripts/check_local_action_refs.py."""

from __future__ import annotations

import importlib.util
import subprocess
import textwrap
from pathlib import Path

# ---------------------------------------------------------------------------
# Load the check_local_action_refs module
# ---------------------------------------------------------------------------
_scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
_spec = importlib.util.spec_from_file_location(
    "check_local_action_refs", _scripts_dir / "check_local_action_refs.py"
)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

check = _module.check
_action_file_exists = _module._action_file_exists
_iter_action_refs = _module._iter_action_refs
_own_repo_action_prefix = _module._own_repo_action_prefix
_verify_action_at_sha = _module._verify_action_at_sha
_DEFAULT_OWN_REPO = _module._DEFAULT_OWN_REPO


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_file(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content))
    return path


def _write_workflow(workflow_dir: Path, name: str, content: str) -> Path:
    return _write_file(workflow_dir / name, content)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "commit.gpgsign", "false")


def _write_action(actions_dir: Path, name: str, filename: str = "action.yml") -> Path:
    return _write_file(
        actions_dir / name / filename,
        """
        name: Test action
        runs:
          using: composite
          steps: []
        """,
    )


_WORKFLOW = """
    jobs:
      test:
        runs-on: ubuntu-latest
        steps:
          - uses: ./.github/actions/{action}
    """


# ---------------------------------------------------------------------------
# _action_file_exists
# ---------------------------------------------------------------------------


class TestActionFileExists:
    def test_action_yml(self, tmp_path: Path) -> None:
        _write_action(tmp_path, "foo", "action.yml")
        assert _action_file_exists(str(tmp_path), "foo")

    def test_action_yaml(self, tmp_path: Path) -> None:
        _write_action(tmp_path, "foo", "action.yaml")
        assert _action_file_exists(str(tmp_path), "foo")

    def test_missing(self, tmp_path: Path) -> None:
        assert not _action_file_exists(str(tmp_path), "foo")


# ---------------------------------------------------------------------------
# _iter_action_refs
# ---------------------------------------------------------------------------

_DEFAULT_PREFIX = f"{_DEFAULT_OWN_REPO}/.github/actions/"


def _ref_names(doc: object, prefix: str = _DEFAULT_PREFIX) -> list[str]:
    return [name for name, _sha in _iter_action_refs(doc, prefix)]


class TestIterActionRefs:
    def test_collects_local_refs(self) -> None:
        doc = {
            "jobs": {
                "a": {
                    "steps": [
                        {"uses": "./.github/actions/foo"},
                        {"uses": "actions/checkout@v4"},
                    ]
                }
            }
        }
        assert _ref_names(doc) == ["foo"]

    def test_collects_own_repo_absolute_refs(self) -> None:
        doc = {
            "jobs": {
                "a": {
                    "steps": [
                        {
                            "uses": "damien-robotsix/robotsix-github-workflows/.github/actions/python-setup@abc123"
                        },
                        {"uses": "actions/checkout@v4"},
                    ]
                }
            }
        }
        assert _ref_names(doc) == ["python-setup"]

    def test_own_repo_prefix_follows_runtime_repository(
        self, monkeypatch
    ) -> None:
        # A rename/fork changes GITHUB_REPOSITORY; the validator must follow
        # the workflows' actual own-repo refs without any source edit.
        monkeypatch.setenv("GITHUB_REPOSITORY", "acme/forked-workflows")
        doc = {
            "jobs": {
                "a": {
                    "steps": [
                        {
                            "uses": "acme/forked-workflows/.github/actions/python-setup@abc123"
                        },
                        {
                            "uses": "damien-robotsix/robotsix-github-workflows/.github/actions/python-setup@abc123"
                        },
                    ]
                }
            }
        }
        # Only the ref matching the runtime repository is treated as own-repo.
        assert _ref_names(doc, _own_repo_action_prefix()) == ["python-setup"]

    def test_non_dict_returns_empty(self) -> None:
        assert _ref_names(None) == []
        assert _ref_names([]) == []
        assert _ref_names({"jobs": None}) == []

    def test_malformed_steps_are_skipped(self) -> None:
        doc = {
            "jobs": {
                "a": {"steps": None},
                "b": {"steps": [None, {"uses": 42}, "not-a-dict"]},
            }
        }
        assert _ref_names(doc) == []


# ---------------------------------------------------------------------------
# _own_repo_action_prefix
# ---------------------------------------------------------------------------


class TestOwnRepoActionPrefix:
    def test_derives_from_github_repository_env(self, monkeypatch) -> None:
        monkeypatch.setenv("GITHUB_REPOSITORY", "acme/forked-workflows")
        assert (
            _own_repo_action_prefix()
            == "acme/forked-workflows/.github/actions/"
        )

    def test_falls_back_to_default_repo(self, monkeypatch) -> None:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
        assert (
            _own_repo_action_prefix()
            == f"{_DEFAULT_OWN_REPO}/.github/actions/"
        )

    def test_explicit_repository_overrides_env(self, monkeypatch) -> None:
        monkeypatch.setenv("GITHUB_REPOSITORY", "acme/forked-workflows")
        assert (
            _own_repo_action_prefix("other/repo")
            == "other/repo/.github/actions/"
        )


# ---------------------------------------------------------------------------
# check() integration tests
# ---------------------------------------------------------------------------


class TestCheck:
    def test_missing_workflow_dir(self, capsys) -> None:
        assert check(workflow_dir="/nonexistent/path") == 0
        captured = capsys.readouterr()
        assert "not found" in captured.out

    def test_no_workflow_files(self, tmp_path: Path, capsys) -> None:
        wf_dir = tmp_path / "workflows"
        wf_dir.mkdir()
        assert check(workflow_dir=str(wf_dir)) == 0
        captured = capsys.readouterr()
        assert "No workflow files" in captured.out

    def test_valid_reference_action_yml(self, tmp_path: Path) -> None:
        wf_dir = tmp_path / "workflows"
        actions_dir = tmp_path / "actions"
        _write_workflow(wf_dir, "ci.yml", _WORKFLOW.format(action="foo"))
        _write_action(actions_dir, "foo", "action.yml")
        assert check(workflow_dir=str(wf_dir), actions_dir=str(actions_dir)) == 0

    def test_valid_reference_action_yaml(self, tmp_path: Path) -> None:
        wf_dir = tmp_path / "workflows"
        actions_dir = tmp_path / "actions"
        _write_workflow(wf_dir, "ci.yml", _WORKFLOW.format(action="foo"))
        _write_action(actions_dir, "foo", "action.yaml")
        assert check(workflow_dir=str(wf_dir), actions_dir=str(actions_dir)) == 0

    def test_missing_action_fails(self, tmp_path: Path, capsys) -> None:
        wf_dir = tmp_path / "workflows"
        actions_dir = tmp_path / "actions"
        _write_workflow(wf_dir, "ci.yml", _WORKFLOW.format(action="foo"))
        assert check(workflow_dir=str(wf_dir), actions_dir=str(actions_dir)) == 1
        captured = capsys.readouterr()
        assert "foo" in captured.err

    def test_non_local_uses_are_ignored(self, tmp_path: Path) -> None:
        wf_dir = tmp_path / "workflows"
        _write_workflow(
            wf_dir,
            "ci.yml",
            """
            jobs:
              test:
                runs-on: ubuntu-latest
                steps:
                  - uses: actions/checkout@v4
                  - uses: owner/repo/.github/workflows/lint.yml@main
            """,
        )
        assert check(workflow_dir=str(wf_dir), actions_dir="/nonexistent") == 0

    def test_invalid_yaml_fails(self, tmp_path: Path, capsys) -> None:
        wf_dir = tmp_path / "workflows"
        wf_dir.mkdir()
        _write_workflow(wf_dir, "ci.yml", "jobs: [unclosed\n")
        assert check(workflow_dir=str(wf_dir)) == 1
        captured = capsys.readouterr()
        assert "invalid YAML" in captured.err

    def test_invalid_local_reference_with_subpath_fails(
        self, tmp_path: Path, capsys
    ) -> None:
        wf_dir = tmp_path / "workflows"
        _write_workflow(
            wf_dir,
            "ci.yml",
            _WORKFLOW.format(action="foo/bar"),
        )
        assert check(workflow_dir=str(wf_dir)) == 1
        captured = capsys.readouterr()
        assert "invalid local action reference" in captured.err

    def test_orphan_check_disabled_by_default(self, tmp_path: Path) -> None:
        wf_dir = tmp_path / "workflows"
        actions_dir = tmp_path / "actions"
        _write_workflow(wf_dir, "ci.yml", _WORKFLOW.format(action="foo"))
        _write_action(actions_dir, "foo")
        _write_action(actions_dir, "orphan")
        assert check(workflow_dir=str(wf_dir), actions_dir=str(actions_dir)) == 0

    def test_orphan_check_flags_unreferenced_action(
        self, tmp_path: Path, capsys
    ) -> None:
        wf_dir = tmp_path / "workflows"
        actions_dir = tmp_path / "actions"
        _write_workflow(wf_dir, "ci.yml", _WORKFLOW.format(action="foo"))
        _write_action(actions_dir, "foo")
        _write_action(actions_dir, "orphan")
        assert (
            check(
                workflow_dir=str(wf_dir),
                actions_dir=str(actions_dir),
                check_orphans=True,
            )
            == 1
        )
        captured = capsys.readouterr()
        assert "orphan" in captured.err

    def test_orphan_check_passes_when_all_referenced(self, tmp_path: Path) -> None:
        wf_dir = tmp_path / "workflows"
        actions_dir = tmp_path / "actions"
        _write_workflow(wf_dir, "ci.yml", _WORKFLOW.format(action="foo"))
        _write_action(actions_dir, "foo")
        assert (
            check(
                workflow_dir=str(wf_dir),
                actions_dir=str(actions_dir),
                check_orphans=True,
            )
            == 0
        )

    def test_reference_in_any_workflow_counts_for_orphan_check(
        self, tmp_path: Path
    ) -> None:
        wf_dir = tmp_path / "workflows"
        actions_dir = tmp_path / "actions"
        _write_workflow(wf_dir, "a.yml", _WORKFLOW.format(action="foo"))
        _write_workflow(wf_dir, "b.yml", _WORKFLOW.format(action="bar"))
        _write_action(actions_dir, "foo")
        _write_action(actions_dir, "bar")
        assert (
            check(
                workflow_dir=str(wf_dir),
                actions_dir=str(actions_dir),
                check_orphans=True,
            )
            == 0
        )


# ---------------------------------------------------------------------------
# own-repo absolute @<sha> verification (ghwf #211)
# ---------------------------------------------------------------------------

_OWN_REPO_WORKFLOW = """
    jobs:
      test:
        runs-on: ubuntu-latest
        steps:
          - uses: {repo}/.github/actions/{action}@{sha}
    """


class TestVerifyActionAtSha:
    """The sha-level check that catches a pin predating the action (#211)."""

    def test_passes_when_action_present_at_sha(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        _init_git_repo(repo)
        actions_dir = repo / ".github" / "actions"
        _write_action(actions_dir, "render-harden")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "add action")
        sha = _git(repo, "rev-parse", "HEAD")
        assert _verify_action_at_sha("render-harden", sha, repo_root=str(repo)) is None

    def test_fails_when_action_absent_at_sha(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        _init_git_repo(repo)
        # First commit predates the action.
        (repo / "README.md").write_text("x\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "init")
        old_sha = _git(repo, "rev-parse", "HEAD")
        # The action is added only in a later commit.
        _write_action(repo / ".github" / "actions", "render-harden")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "add action")
        error = _verify_action_at_sha(
            "render-harden", old_sha, repo_root=str(repo)
        )
        assert error is not None
        assert old_sha in error

    def test_unfetchable_sha_is_error_naming_the_sha(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        _init_git_repo(repo)
        (repo / "README.md").write_text("x\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "init")
        missing_sha = "0" * 40
        error = _verify_action_at_sha(
            "render-harden", missing_sha, repo_root=str(repo)
        )
        assert error is not None
        assert missing_sha in error


class TestCheckOwnRepoShaPin:
    """End-to-end: check() flags a workflow pinning an action @<absent sha>."""

    def test_check_passes_when_action_present_at_sha(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
        repo = tmp_path / "repo"
        _init_git_repo(repo)
        actions_dir = repo / ".github" / "actions"
        _write_action(actions_dir, "render-harden")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "add action")
        sha = _git(repo, "rev-parse", "HEAD")
        wf_dir = repo / ".github" / "workflows"
        _write_workflow(
            wf_dir,
            "ci.yml",
            _OWN_REPO_WORKFLOW.format(
                repo=_DEFAULT_OWN_REPO, action="render-harden", sha=sha
            ),
        )
        assert (
            check(
                workflow_dir=str(wf_dir),
                actions_dir=str(actions_dir),
                repo_root=str(repo),
            )
            == 0
        )

    def test_check_fails_when_action_absent_at_sha(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
        repo = tmp_path / "repo"
        _init_git_repo(repo)
        (repo / "README.md").write_text("x\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "init")
        old_sha = _git(repo, "rev-parse", "HEAD")
        actions_dir = repo / ".github" / "actions"
        _write_action(actions_dir, "render-harden")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "add action")
        wf_dir = repo / ".github" / "workflows"
        _write_workflow(
            wf_dir,
            "ci.yml",
            _OWN_REPO_WORKFLOW.format(
                repo=_DEFAULT_OWN_REPO, action="render-harden", sha=old_sha
            ),
        )
        assert (
            check(
                workflow_dir=str(wf_dir),
                actions_dir=str(actions_dir),
                repo_root=str(repo),
            )
            == 1
        )
        captured = capsys.readouterr()
        assert old_sha in captured.err
