import io

import pytest

from tools.release import Release, ReleaseError, github_output, main, parse_tag, plan, release_notes

CHANGELOG = """\
# Changelog

All notable changes are documented here.

## [Unreleased]

### Added
- Something not released yet.

## [1.0.10] - 2027-03-01

### Fixed
- A later patch.

## [1.0.1] - 2027-02-01

### Fixed
- Retry after a lost connection.

## [1.0.0] - 2027-01-01

### Added
- First stable release.

[unreleased]: https://example.invalid/compare/v1.0.10...HEAD
[1.0.1]: https://example.invalid/compare/v1.0.0...v1.0.1
[1.0.0]: https://example.invalid/releases/tag/v1.0.0
"""

ONLY_1_0_10 = """\
## [1.0.10] - 2027-03-01

- A later patch.
"""

SUBSECTIONS = """\
## [1.0.0] - 2027-01-01

### Added
- First stable release.

### Fixed
- Nothing yet.

## [0.9.0] - 2026-12-01

- Older.
"""

OWN_LINK = """\
## [1.0.0] - 2027-01-01

- See [the issue].

[the issue]: https://example.invalid/issues/44
[1.0.0]: https://example.invalid/releases/tag/v1.0.0
"""

FENCED_HEADING = """\
## [1.0.0] - 2027-01-01

- Headings in notes:

```md
## not a section
```

## [0.9.0] - 2026-12-01

- Older.
"""

EMPTY_SECTION = """\
# Changelog

## [2.0.0] - 2027-04-01

## [1.0.0] - 2027-01-01

### Added
- First stable release.
"""

ONLY_LINKS = """\
## [2.0.0] - 2027-04-01

[2.0.0]: https://example.invalid/releases/tag/v2.0.0
"""

TWICE = """\
# Changelog

## [1.0.0] - 2027-01-02

- Second copy.

## [1.0.0] - 2027-01-01

- First copy.
"""

FIRST_RELEASE_NOTES = "### Added\n- First stable release.\n"


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v1.2.3", Release(tag="v1.2.3", version="1.2.3", prerelease=False)),
        ("v0.0.1", Release(tag="v0.0.1", version="0.0.1", prerelease=False)),
        ("v10.20.30", Release(tag="v10.20.30", version="10.20.30", prerelease=False)),
        ("v0.0.1rc1", Release(tag="v0.0.1rc1", version="0.0.1rc1", prerelease=True)),
        ("v2.0.0rc0", Release(tag="v2.0.0rc0", version="2.0.0rc0", prerelease=True)),
        ("v1.0.0rc12", Release(tag="v1.0.0rc12", version="1.0.0rc12", prerelease=True)),
    ],
    ids=["final", "zero-major", "multi-digit", "rc", "rc0", "rc-multi-digit"],
)
def test_parse_tag_gives_the_canonical_pep440_version_after_the_v(tag, expected):
    # when
    release = parse_tag(tag)
    # then
    assert release == expected


@pytest.mark.parametrize(
    ("tag", "index"),
    [("v1.2.3", "pypi"), ("v1.2.3rc1", "testpypi")],
    ids=["final-to-pypi", "rc-to-testpypi"],
)
def test_parse_tag_routes_a_final_tag_to_pypi_and_an_rc_tag_to_testpypi(tag, index):
    # when
    release = parse_tag(tag)
    # then
    assert release.index == index


@pytest.mark.parametrize(
    "tag",
    [
        "1.2.3",
        "V1.2.3",
        "refs/tags/v1.2.3",
        "v1.2",
        "v1",
        "v1.2.3.4",
        "v1.2.3-rc1",
        "v1.2.3.rc1",
        "v1.2.3-rc.1",
        "v1.2.3RC1",
        "v1.2.3rc",
        "v1.2.3c1",
        "v1.2.3a1",
        "v1.2.3b1",
        "v1.2.3.post1",
        "v1.2.3.dev1",
        "v1.2.3+local",
        "v01.2.3",
        "v1.02.3",
        "v1.2.03",
        "v1.2.3rc01",
        "v١.2.3",
        "v1.2.3\n",
        " v1.2.3",
        "v",
        "",
    ],
)
def test_parse_tag_rejects_every_other_shape(tag):
    # when / then
    with pytest.raises(ReleaseError, match=r"vX\.Y\.Z or vX\.Y\.ZrcN"):
        parse_tag(tag)


def test_release_notes_are_the_body_of_the_version_section_without_version_links():
    # when
    notes = release_notes(CHANGELOG, "1.0.0")
    # then
    assert notes == FIRST_RELEASE_NOTES


def test_release_notes_stop_at_the_next_section():
    # when
    notes = release_notes(CHANGELOG, "1.0.1")
    # then
    assert notes == "### Fixed\n- Retry after a lost connection.\n"


def test_release_notes_do_not_take_a_longer_version_with_the_same_prefix():
    # when / then
    with pytest.raises(ReleaseError, match=r"no '## \[1\.0\.1\]' section"):
        release_notes(ONLY_1_0_10, "1.0.1")


def test_release_notes_keep_blank_lines_between_subsections():
    # when
    notes = release_notes(SUBSECTIONS, "1.0.0")
    # then
    assert notes == "### Added\n- First stable release.\n\n### Fixed\n- Nothing yet.\n"


def test_release_notes_keep_a_link_definition_the_section_uses():
    # when
    notes = release_notes(OWN_LINK, "1.0.0")
    # then
    assert notes == "- See [the issue].\n\n[the issue]: https://example.invalid/issues/44\n"


def test_release_notes_do_not_end_at_a_heading_inside_a_code_block():
    # when
    notes = release_notes(FENCED_HEADING, "1.0.0")
    # then
    assert notes == "- Headings in notes:\n\n```md\n## not a section\n```\n"


def test_release_notes_accept_crlf_line_endings():
    # given
    changelog = CHANGELOG.replace("\n", "\r\n")
    # when
    notes = release_notes(changelog, "1.0.0")
    # then
    assert notes == FIRST_RELEASE_NOTES


@pytest.mark.parametrize(
    "heading",
    ["## [1.0.0]", "## [1.0.0] - 2027-01-01", "## [1.0.0]\t2027-01-01"],
    ids=["bare", "with-date", "tab"],
)
def test_release_notes_accept_a_level_2_bracketed_version_heading(heading):
    # when
    notes = release_notes(f"{heading}\n- Notes.\n", "1.0.0")
    # then
    assert notes == "- Notes.\n"


@pytest.mark.parametrize(
    "heading",
    [
        "## [1.0.0]-2027-01-01",
        "## [1.0.0](https://example.invalid)",
        "### [1.0.0]",
        "## 1.0.0",
        "##[1.0.0]",
    ],
    ids=["dash-glued", "inline-link", "level-3", "no-brackets", "no-space"],
)
def test_release_notes_ignore_any_other_heading_shape(heading):
    # when / then
    with pytest.raises(ReleaseError, match=r"no '## \[1\.0\.0\]' section"):
        release_notes(f"{heading}\n- Notes.\n", "1.0.0")


def test_release_notes_fail_when_the_version_has_no_section():
    # when / then
    with pytest.raises(ReleaseError, match=r"CHANGELOG\.md has no '## \[1\.1\.0\]' section"):
        release_notes(CHANGELOG, "1.1.0")


@pytest.mark.parametrize(
    "changelog",
    [EMPTY_SECTION, ONLY_LINKS],
    ids=["nothing", "only-version-links"],
)
def test_release_notes_fail_when_the_section_is_empty(changelog):
    # when / then
    with pytest.raises(ReleaseError, match=r"'## \[2\.0\.0\]' section is empty"):
        release_notes(changelog, "2.0.0")


def test_release_notes_fail_when_the_version_has_two_sections():
    # when / then
    with pytest.raises(ReleaseError, match=r"2 '## \[1\.0\.0\]' sections"):
        release_notes(TWICE, "1.0.0")


def test_plan_of_a_final_tag_carries_its_release_notes(tmp_path):
    # given
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    # when
    release, notes = plan("v1.0.0", changelog)
    # then
    assert (release.version, notes) == ("1.0.0", FIRST_RELEASE_NOTES)


def test_plan_of_a_final_tag_fails_without_a_changelog_section(tmp_path):
    # given
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    # when / then
    with pytest.raises(ReleaseError, match=r"no '## \[1\.1\.0\]' section"):
        plan("v1.1.0", changelog)


def test_plan_of_a_final_tag_fails_when_the_changelog_cannot_be_read(tmp_path):
    # when / then
    with pytest.raises(ReleaseError, match=r"cannot read .*CHANGELOG\.md"):
        plan("v1.0.0", tmp_path / "CHANGELOG.md")


def test_plan_of_an_rc_tag_does_not_read_the_changelog(tmp_path):
    # when
    release, notes = plan("v1.1.0rc1", tmp_path / "missing.md")
    # then
    assert (release.index, notes) == ("testpypi", None)


def test_plan_rejects_a_malformed_tag_before_reading_the_changelog(tmp_path):
    # when / then
    with pytest.raises(ReleaseError, match=r"'v1\.0\.0-rc1' is not a release tag"):
        plan("v1.0.0-rc1", tmp_path / "missing.md")


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v1.0.0", "version=1.0.0\nindex=pypi\n"),
        ("v1.0.0rc2", "version=1.0.0rc2\nindex=testpypi\n"),
    ],
    ids=["final", "rc"],
)
def test_github_output_lists_version_and_index_as_step_outputs(tag, expected):
    # given
    release = parse_tag(tag)
    # when
    lines = github_output(release)
    # then
    assert lines == expected


def test_main_of_a_final_tag_writes_the_notes_and_prints_the_step_outputs(tmp_path):
    # given
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    notes = tmp_path / "notes.md"
    stdout, stderr = io.StringIO(), io.StringIO()
    argv = ["v1.0.0", "--changelog", str(changelog), "--notes", str(notes)]
    # when
    status = main(argv, stdout, stderr)
    # then
    assert (status, stdout.getvalue(), stderr.getvalue(), notes.read_text(encoding="utf-8")) == (
        0,
        "version=1.0.0\nindex=pypi\n",
        "",
        FIRST_RELEASE_NOTES,
    )


def test_main_of_an_rc_tag_prints_the_step_outputs_and_writes_no_notes(tmp_path):
    # given
    notes = tmp_path / "notes.md"
    stdout, stderr = io.StringIO(), io.StringIO()
    argv = ["v1.1.0rc1", "--changelog", str(tmp_path / "missing.md"), "--notes", str(notes)]
    # when
    status = main(argv, stdout, stderr)
    # then
    assert (status, stdout.getvalue(), stderr.getvalue(), notes.exists()) == (
        0,
        "version=1.1.0rc1\nindex=testpypi\n",
        "",
        False,
    )


@pytest.mark.parametrize(
    ("tag", "reason"),
    [
        ("v1.0.0-rc1", "release: 'v1.0.0-rc1' is not a release tag"),
        ("v1.1.0", "release: CHANGELOG.md has no '## [1.1.0]' section"),
    ],
    ids=["malformed-tag", "final-without-section"],
)
def test_main_refusal_exits_1_with_the_reason_on_stderr_and_nothing_else(tmp_path, tag, reason):
    # given
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(CHANGELOG, encoding="utf-8")
    notes = tmp_path / "notes.md"
    stdout, stderr = io.StringIO(), io.StringIO()
    argv = [tag, "--changelog", str(changelog), "--notes", str(notes)]
    # when
    status = main(argv, stdout, stderr)
    # then
    assert (status, stdout.getvalue(), stderr.getvalue().startswith(reason), notes.exists()) == (
        1,
        "",
        True,
        False,
    )
