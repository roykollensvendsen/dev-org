"""The ``[limits]`` table and the two folders (DEL-R11, DEL-R28, DEL-E16).

``dev_org.config`` owns reading the limits from ``~/.config/dev-org/config.toml``
and naming the two folders dev-org uses (XDG_CONFIG_HOME / XDG_STATE_HOME
move them). These tests prove the DEL-R11 behaviour: an absent line means the
spec's default, a duration is a whole number above zero followed by s/m/h, and
a file or value that does not parse raises a SettingsError naming the file,
line and key. ``dev_org.service.pending_limits`` turns that into the start
guard of DEL-R11: a bad file returns exit code 1 and prints the report, so the
loop command starts nothing. A test moves the folders with its environment so
the operator's two folders are never touched (DEL-R38).
"""

from __future__ import annotations

import pathlib

import pytest

from dev_org import config
from dev_org.config import SettingsError, limits
from dev_org.service import pending_limits


def write_settings(tmp_path: pathlib.Path, text: str) -> pathlib.Path:
    """Write a settings file under the test's config folder and return it."""
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_absent_file_means_the_defaults(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No config.toml, or no [limits] table: every limit is the spec default."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    defaulted = limits()
    assert defaulted.look_every_s == 60
    assert defaulted.attempt_time_s == 1800
    assert defaulted.attempts_per_issue == 3
    assert defaulted.running_at_once == 2
    assert defaulted.quiet_after_s == 600
    assert defaulted.local_checks_time_s == 600
    assert defaulted.checks_time_s == 3600
    assert defaulted.configured == frozenset()


def test_a_duration_reads_to_seconds(tmp_path: pathlib.Path) -> None:
    """``10m`` reads as 600 seconds; ``s``, ``m`` and ``h`` all parse."""
    path = write_settings(
        tmp_path,
        '[limits]\nlook_every = "90s"\nattempt_time = "30m"\nchecks_time = "1h"\n',
    )
    got = limits(path)
    assert got.look_every_s == 90
    assert got.attempt_time_s == 1800
    assert got.checks_time_s == 3600
    assert got.configured == frozenset({"look_every", "attempt_time", "checks_time"})


def test_a_count_reads_as_is(tmp_path: pathlib.Path) -> None:
    """Counts are whole numbers; the ones present override the defaults."""
    path = write_settings(tmp_path, "[limits]\nattempts_per_issue = 5\nrunning_at_once = 2\n")
    got = limits(path)
    assert got.attempts_per_issue == 5
    assert got.running_at_once == 2


def test_absent_lines_stay_at_defaults_while_others_are_set(tmp_path: pathlib.Path) -> None:
    """A table that names one key leaves the rest at the spec defaults."""
    path = write_settings(tmp_path, '[limits]\nlook_every = "30s"\n')
    got = limits(path)
    assert got.look_every_s == 30
    assert got.attempt_time_s == 1800  # not set: default


def test_a_duration_value_that_does_not_parse_names_file_line_and_key(
    tmp_path: pathlib.Path,
) -> None:
    """``0s`` is not above zero, ``1.5s`` is not whole, ``10`` has no unit."""
    path = write_settings(tmp_path, '[limits]\nlook_every = "0s"\n')
    with pytest.raises(SettingsError) as caught:
        limits(path)
    report = caught.value.report()
    assert str(path) in report
    assert "look_every" in report
    assert "line 2" in report


def test_a_missing_unit_is_a_parse_failure(tmp_path: pathlib.Path) -> None:
    """``10`` alone (no unit) is refused."""
    path = write_settings(tmp_path, '[limits]\nattempt_time = "10"\n')
    with pytest.raises(SettingsError):
        limits(path)


def test_a_non_numeric_duration_is_refused(tmp_path: pathlib.Path) -> None:
    """``fast`` is not a duration."""
    path = write_settings(tmp_path, '[limits]\nquiet_after = "fast"\n')
    with pytest.raises(SettingsError) as caught:
        limits(path)
    assert "quiet_after" in caught.value.report()


def test_a_non_positive_count_is_refused(tmp_path: pathlib.Path) -> None:
    """``attempts_per_issue = 0`` is not above zero."""
    path = write_settings(tmp_path, "[limits]\nattempts_per_issue = 0\n")
    with pytest.raises(SettingsError):
        limits(path)


def test_a_file_that_is_not_valid_toml_is_a_settings_error(tmp_path: pathlib.Path) -> None:
    """A file that does not parse starts nothing: exit-1-shaped error."""
    path = write_settings(tmp_path, "[limits\nbad = = =\n")
    with pytest.raises(SettingsError):
        limits(path)


def test_durable_duration_parser_rejects_bad_forms() -> None:
    """The pure parser: whole, above zero, and a unit are all required."""
    for bad in ("0s", "-10s", "1.5s", "1.5m", "10", "s", "10x", "1.0h", ""):
        assert isinstance(_duration(bad), SettingsError)


def test_durable_duration_parser_accepts_every_unit() -> None:
    assert _duration("1s") == 1
    assert _duration("90s") == 90
    assert _duration("1m") == 60
    assert _duration("15m") == 900
    assert _duration("1h") == 3600
    assert _duration("24h") == 86400


def _duration(raw: str) -> int | SettingsError:
    """The module's duration parser, one unit at a time."""
    return config._parse_duration(raw, file=pathlib.Path("x.toml"), line=1, key="k")  # noqa: SLF001


# -- the two folders of DEL-R28 --------------------------------------------


def test_the_folders_follow_xdg(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``XDG_CONFIG_HOME`` and ``XDG_STATE_HOME`` move the two folders."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "s"))
    assert config.config_dir() == tmp_path / "c" / "dev-org"
    assert config.state_dir() == tmp_path / "s" / "dev-org"
    assert config.settings_file() == tmp_path / "c" / "dev-org" / "config.toml"


def test_settings_error_carries_the_key_and_line(
    tmp_path: pathlib.Path,
) -> None:
    err = SettingsError("bad", file=tmp_path / "config.toml", key="quiet_after", line=7)
    assert err.key == "quiet_after"
    assert err.line == 7
    report = err.report()
    assert "config.toml" in report
    assert "line 7" in report
    assert "quiet_after" in report


def test_a_bad_settings_file_starts_nothing_and_exits_1(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """DEL-R11's start guard: a bad ``[limits]`` value exits 1, naming file/line/key."""
    folder = tmp_path / "config"
    folder.mkdir(parents=True)
    bad = folder / "dev-org" / "config.toml"
    bad.parent.mkdir(parents=True)
    bad.write_text('[limits]\nlook_every = "1.5s"\n', encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(folder))
    pending = pending_limits()
    assert pending == 1
    out = capsys.readouterr().out
    assert "look_every" in out
    assert "line 2" in out
