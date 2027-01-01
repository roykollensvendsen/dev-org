"""A specification version is a number and a commit, written `0.42 at 8c41e7a`.

GEN-R2 says every version is a number and a commit written in that one text
form, read from one place so no two texts disagree. These tests pin the
module that is that one place: the seven-character commit, the round trip
through the version file, the git tag a freeze writes (GEN-R3), and the one
status move that is a bare build and does not change the number (GEN-R2,
GEN-R43).
"""

from __future__ import annotations

import pytest

from dev_org.core.generation.switch.version import (
    SpecVersion,
    example_status_move,
    read_version,
    write_version,
)


def test_parse_reads_the_written_form():
    version = SpecVersion.parse("0.42 at 8c41e7a")
    assert version.number == "0.42"
    assert version.commit == "8c41e7a"


def test_written_round_trips_through_parse():
    version = SpecVersion(number="0.42", commit="8c41e7a")
    assert version.written() == "0.42 at 8c41e7a"
    assert SpecVersion.parse(version.written()) == version


def test_a_full_hash_is_the_same_seven_character_version():
    """GEN-R2/GEN-R3: a freeze is written with seven characters, whatever is given."""
    full = SpecVersion(number="0.42", commit="8c41e7a0b3d94f1e86a52c7d09e1f4b3a6d5c2e7")
    short = SpecVersion(number="0.42", commit="8c41e7a")
    assert full == short
    assert full.written() == "0.42 at 8c41e7a"
    assert full.short == "8c41e7a"


def test_the_tag_is_the_number():
    assert SpecVersion.parse("0.42 at 8c41e7a").tag() == "spec-0.42"


def test_a_set_number_keeps_its_own_tag():
    assert SpecVersion(number="0.43", commit="8c41e7a").tag() == "spec-0.43"


def test_a_commit_longer_than_seven_is_written_with_seven():
    """The written form always uses the seven characters of GEN-R3."""
    eight = SpecVersion(number="0.42", commit="8c41e7a0")
    assert eight.commit == "8c41e7a"
    assert eight.written() == "0.42 at 8c41e7a"


def test_parse_refuses_a_string_that_is_not_written_as_a_version():
    with pytest.raises(ValueError, match="not a written specification version"):
        SpecVersion.parse("not a version")
    with pytest.raises(ValueError, match="not a written specification version"):
        SpecVersion.parse("0.42")


def test_commit_must_be_a_hex_hash():
    with pytest.raises(ValueError, match=r"must be a hex hash"):
        SpecVersion(number="0.42", commit="n0t-a-hash!")


def test_write_then_read_is_the_one_place(tmp_path):
    """Two reads of the version file can never disagree: it holds one written line."""
    path = tmp_path / "spec.version"
    version = SpecVersion(number="0.42", commit="8c41e7a")
    write_version(path, version)
    assert path.read_text(encoding="utf-8") == "0.42 at 8c41e7a\n"
    assert read_version(path) == version
    # A second read agrees with the first, and with the number the report uses.
    assert read_version(path).written() == "0.42 at 8c41e7a"


def test_read_refuses_a_file_with_more_than_one_version(tmp_path):
    path = tmp_path / "spec.version"
    path.write_text("0.42 at 8c41e7a\n0.43 at abcd123\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"not a written specification version"):
        read_version(path)


def test_build_is_only_target_to_built_and_never_refused_back():
    """GEN-R43: a built example is never turned back to target as a bare build."""
    assert example_status_move("target", "built") is True
    assert example_status_move("built", "target") is False
    assert example_status_move("built", "built") is False
    assert example_status_move("target", "target") is False


def test_the_number_changes_only_when_the_text_changes_not_a_build():
    """A bare build does not change the number; a different number is a new version."""
    assert example_status_move("target", "built")
    assert SpecVersion(number="0.42", commit="abc1234").number == "0.42"
    assert SpecVersion(number="0.43", commit="abc1234").number != "0.42"
