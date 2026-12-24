"""The path arguments of ``python -m tools.guards`` (#92): a directory is checked, never skipped."""

import pytest

from tests.support.guards import commit_everything, commits, guarded_repository, run_guards
from tools.guards.core import ROOT, expand

KOREAN = "x = 1  # 한국어 주석\n"
LOOP = "def test_a():\n    # when\n    for _ in ():\n        pass\n    # then\n    assert True\n"
FILES = {
    "notes/korean.py": KOREAN,
    "notes/data.bin": "",
    "clean/module.py": "x = 1\n",
    "ignored/korean.py": KOREAN,
    ".gitignore": "ignored/\n",
}
KNOWN = [ROOT / "tests/unit/test_a.py", ROOT / "tests/unit/tools/test_b.py", ROOT / "src/x.py"]


def test_expand_directory_gives_the_known_files_under_it():
    # when
    files, unmatched = expand([ROOT / "tests"], KNOWN)
    # then
    assert (files, unmatched) == (KNOWN[:2], [])


def test_expand_file_and_its_directory_gives_the_file_once():
    # given
    file = ROOT / "tools/guards/core.py"
    # when
    files, unmatched = expand([file, ROOT / "tools"], [file])
    # then
    assert (files, unmatched) == ([file], [])


@pytest.mark.parametrize(
    "argument",
    [ROOT / "tests/unti", ROOT / "docs", ROOT.parent, ROOT.parent / "elsewhere"],
    ids=["typo", "no-known-file", "parent-of-the-repository", "outside-the-repository"],
)
def test_expand_argument_without_a_file_is_unmatched(argument):
    # when
    files, unmatched = expand([ROOT / "src", argument], KNOWN)
    # then
    assert (files, unmatched) == ([ROOT / "src/x.py"], [argument])


def test_expand_gives_a_file_the_name_git_knows_it_by(tmp_path):
    # given
    root = guarded_repository(
        tmp_path, {"tests/unit/test_loop.py": LOOP, ".gitignore": "Alias.py\n"}
    )
    (root / "Alias.py").hardlink_to(root / "tests/unit/test_loop.py")
    # when
    result = run_guards(root, "Alias.py")
    # then
    assert result == (1, "guards: 1 violation(s) (1 of 1 file(s) checked)")


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["notes"], (1, "guards: 1 violation(s) (1 of 2 file(s) checked)")),
        (["notes/korean.py"], (1, "guards: 1 violation(s) (1 of 1 file(s) checked)")),
        (["clean"], (0, "guards: 0 violation(s) (1 of 1 file(s) checked)")),
        (["notes/data.bin"], (0, "guards: 0 violation(s) (0 of 1 file(s) checked)")),
        (["ignored/korean.py"], (1, "guards: 1 violation(s) (1 of 1 file(s) checked)")),
        (["ignored"], (2, "guards: no file to check at: ignored")),
        (["claen"], (2, "guards: no file to check at: claen")),
        (["clean", "claen"], (2, "guards: no file to check at: claen")),
        ([".", "claen"], (2, "guards: no file to check at: claen")),
        (
            ["--changed", "clean"],
            (2, "python -m tools.guards: error: --changed takes no PATH"),
        ),
    ],
    ids=[
        "directory",
        "file",
        "clean-directory",
        "no-checker",
        "ignored-file",
        "ignored-directory",
        "typo",
        "one-good-one-typo",
        "root-and-typo",
        "changed-and-path",
    ],
)
def test_guards_arguments_give_an_exit_code_and_say_what_was_checked(tmp_path, arguments, expected):
    # given
    root = guarded_repository(tmp_path, FILES)
    # when
    result = run_guards(root, *arguments)
    # then
    assert result == expected


def test_guards_do_not_count_a_file_that_is_not_utf8_as_checked(tmp_path):
    # given
    root = guarded_repository(tmp_path, FILES)
    (root / "clean/module.py").write_bytes(b"x = 1  # caf\xe9\n")
    # when
    result = run_guards(root, "clean")
    # then
    assert result == (0, "guards: 0 violation(s) (0 of 1 file(s) checked)")


def test_guards_repository_root_is_the_full_scan(tmp_path):
    # given
    root = guarded_repository(tmp_path, FILES)
    # when
    results = run_guards(root), run_guards(root, ".")
    # then
    assert results[0] == results[1]
    assert "full scan" in results[0][1]


def test_guards_changed_on_a_clean_tree_says_that_nothing_was_checked(tmp_path):
    # given
    root = guarded_repository(tmp_path, FILES)
    commit_everything(root)
    # when
    result = run_guards(root, "--changed")
    # then
    assert result == (0, "guards: no file changed vs HEAD, so nothing was checked")


@pytest.mark.thread_unsafe(reason="sets environment variables of the process")
def test_the_helpers_ignore_the_git_environment_of_the_caller(tmp_path, monkeypatch):
    # given: what git exports to a hook in a linked worktree, and a list that ignores everything
    other = guarded_repository(tmp_path / "other", {})
    ignore = tmp_path / "config/git/ignore"
    ignore.parent.mkdir(parents=True)
    ignore.write_text("*\n")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    # when
    root = guarded_repository(tmp_path / "own", FILES)
    commit_everything(root)
    result = run_guards(root, "notes")
    # then
    assert (commits(root), commits(other)) == (1, 0)
    assert result == (1, "guards: 1 violation(s) (1 of 2 file(s) checked)")
