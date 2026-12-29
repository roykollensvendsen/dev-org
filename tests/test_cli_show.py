"""The one issue, the engine's account and the hub's health (CLI-R22 to CLI-R24).

These pin the contract of issue t-GH-395 at the commands themselves, with
the board, the log and the clock replaced by the seams of the command
modules, so the story is the reference story of the command-line page:

- ``show`` prints the issue, the read line, then the rows in the page's
  order; a row with no answer yet says so in words.
- ``transcript`` prints the newest five entries of the newest attempt,
  oldest first, under a header that says whose account it is; no secret,
  environment value or file content appears, and each secret stands as
  ``[REDACTED]``.
- ``doctor`` makes the checks DEL-R32 names, one row each: name, state
  and what was found, in DEL-E2 order, with the states ``ok``, ``note``
  and ``MISSING``.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from tests.narrow_records import IssueRecordsOnly

from dev_org import cli, cli_view
from dev_org.commands import doctor as doctor_module
from dev_org.commands import lessons as lessons_module
from dev_org.commands import transcript as transcript_module
from dev_org.commands.status import show_gather, show_render
from dev_org.core.board import BoardIssue
from dev_org.follow import steps as follow_steps
from dev_org.follow import watch as follow_watch
from dev_org.redaction import redact_strict
from dev_org.session_history_wiring import Entry, transcript_entries
from dev_org.state.models import Attempt as dev_org_models_Attempt
from dev_org.state.models import Event as dev_org_models_Event
from dev_org.state.models import Task as dev_org_models_Task

#: The moment the reference story is read: 2026-12-02, 09:31 UTC.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()

#: The repository the commands read, as ``status`` and ``next`` name it.
REPO = "roykollensvendsen/dev-org"


def _files(*names: str) -> str:
    """An issue body whose "Expected files" list names the files."""
    bullets = "".join(f"- {name}\n" for name in names)
    return f"## Expected files\n\n{bullets}"


BODY_FILES = _files("src/shop/cart.py")


def _issue(  # noqa: PLR0913 - the story names every fact of an issue
    number: str,
    title: str,
    *,
    labels: tuple[str, ...] = (),
    blocked: tuple[str, ...] = (),
    pr: bool = False,
    body: str = BODY_FILES,
) -> BoardIssue:
    """One issue of the reference story."""
    return BoardIssue(
        external_id=number,
        title=title,
        labels=frozenset(labels),
        has_open_pr=pr,
        body=body,
        dependencies={str(dep): "open" for dep in blocked},
    )


#: The story of the command-line page as the board holds it at 09:31.
ISSUES = {
    issue.external_id: issue
    for issue in (
        _issue("10", "Epic: Make the shop whole", labels=("type:epic",)),
        _issue("11", "The cart total includes shipping", labels=("prio:2",)),
        _issue(
            "12",
            "An empty cart says so instead of showing a blank page",
            labels=("ready", "prio:2"),
            pr=True,
        ),
        _issue("13", "Prices show two decimals everywhere", labels=("ready", "prio:2")),
        _issue(
            "14",
            "Checkout keeps the cart when the connection drops",
            labels=("ready", "prio:3"),
            blocked=("12",),
        ),
        _issue("15", "Choose between card and invoice at checkout", labels=("needs:human", "prio:2")),
        _issue("16", "Orders can be exported as a spreadsheet", labels=("partial", "prio:3")),
        _issue(
            "17",
            "The order confirmation e-mail shows the delivery date",
            labels=("ready", "prio:3"),
            body=_files("src/shop/email.py"),
        ),
    )
}


def _attempt(status: str, started: datetime, ended: datetime | None = None) -> SimpleNamespace:
    """One attempt of the story, as the durable log holds it."""
    return SimpleNamespace(status=status, started_at=started, ended_at=ended)


# --------------------------------------------------------------------------
# The facts of the story: what the rows of one issue hold at 09:31
# --------------------------------------------------------------------------

FACTS_13 = show_gather.Facts(
    attempts=(_attempt("running", NOW - timedelta(minutes=9, seconds=58)),),
    attempt_number=1,
    failed=0,
    engine="opencode",
    model="deepseek-v4-flash",
    node="local",
    branch="devorg/13-two-decimal-prices",
    commits='1: "fix: Format every price with two decimals", 4 files, 09:27',
    latest="09:30 edited shop/templates/cart.html (claimed)",
    last_sign=NOW - timedelta(seconds=20),
)

FACTS_14 = show_gather.Facts()

FACTS_15 = show_gather.Facts(
    attempts=(_attempt("waiting", NOW - timedelta(minutes=50), NOW - timedelta(minutes=41)),),
    attempt_number=1,
    failed=0,
    engine="opencode",
    model="deepseek-v4-flash",
    node="local",
    ended="it stopped to ask",
    used="18m 44s, 58k tokens, USD 0.17 (claimed)",
    branch="devorg/15-card-or-invoice",
    you_asks=(
        "Which payment provider should invoices use: the card provider's own "
        "invoice product, or a separate one?"
    ),
    you_since=NOW - timedelta(minutes=41),
    you_commands=('dev-org answer 15 "<your answer>"',),
)

FACTS_16 = show_gather.Facts(
    attempts=(_attempt("completed", NOW - timedelta(days=1), NOW - timedelta(days=1)),),
    attempt_number=1,
    failed=0,
    engine="opencode",
    model="deepseek-v4-flash",
    node="local",
    ended="out of time",
    used="30m 00s, 96k tokens, USD 0.27 (claimed)",
    branch="devorg/16-orders-export",
    commits='3: "chore: Keep unfinished work on orders export", 2 files, yesterday 16:39',
    checks="local: 2 tests failed, yesterday 16:40",
    pr="#19, a draft, labelled partial and needs:split",
    you_asks=(
        "#16 keeps criteria 1 and 2 (claimed) and goes on from PR #19\n"
        "a new issue takes criteria 3 and 4:\n"
        '"The order spreadsheet has one row for each order line"'
    ),
    you_since=NOW - timedelta(days=1),
    you_commands=("dev-org approve 16",),
)

FACTS_12 = show_gather.Facts(
    attempts=(_attempt("completed", NOW - timedelta(minutes=20), NOW - timedelta(minutes=10, seconds=20)),),
    attempt_number=1,
    failed=0,
    pr_ref="PR #22",
)

FACTS = {"12": FACTS_12, "13": FACTS_13, "14": FACTS_14, "15": FACTS_15, "16": FACTS_16}


# --------------------------------------------------------------------------
# The doctor's story: the rows DEL-E2 names, all in place
# --------------------------------------------------------------------------

#: The DEL-E2 rows as they stand with everything in place, in page order.
ROWS_ALL_OK = (
    ("program", "version 1.0.0, installed, not a development checkout"),
    ("folders", "~/.config/dev-org and ~/.local/state/dev-org, yours only"),
    ("git", "installed"),
    ("identity", "dev-org's own GitHub identity: id and key in place"),
    ("github", f"{REPO}: may read issues, push, open and merge PRs"),
    ("main", "protected: it changes only through a pull request"),
    ("clone", f"dev-org's own clone of {REPO}, up to date"),
    ("engine", "opencode 2.4.3, the version dev-org was tested with"),
    ("model", "deepseek-v4-flash answers, and the engine uses it"),
    ("checks", "the project's check command is set and starts"),
    ("log", "the log store answers"),
    ("tmux", "installed"),
    ("loop", "not running; no other loop on this hub"),
    ("leftovers", "nothing dev-org made is left without a delivery"),
)


def _rows(**overrides: doctor_module.Row) -> list[doctor_module.Row]:
    """The DEL-E2 rows, with the named rows replaced by the story."""
    rows = [doctor_module.Row(name=name, state="ok", found=found) for name, found in ROWS_ALL_OK]
    return [overrides.get(row.name, row) for row in rows]


# --------------------------------------------------------------------------
# The seams: the story replaces the board, the log, the engine and the clock
# --------------------------------------------------------------------------


def _story_issue(_repo: str, number: str) -> BoardIssue | None:
    return ISSUES.get(number)


def _story_facts(_store: object, number: str) -> show_gather.Facts:
    return FACTS.get(number, show_gather.Facts())


def _story_attempts(_store: object, number: str) -> list[SimpleNamespace]:
    return list(FACTS.get(number, show_gather.Facts()).attempts)


def _story_session(_store: object, _number: str, _attempt: object) -> str | None:
    return "sess-13"


def _story_entries(_session_id: str) -> list:
    entries = []
    for i in range(46):
        at = NOW - timedelta(minutes=46 - i)
        if i in (10, 20, 30):
            entries.append(Entry(at=at, kind="thinks", text=f"reasoning about step {i}"))
        else:
            kind = "does" if i % 2 == 0 else "says"
            entries.append(Entry(at=at, kind=kind, text=f"entry {i}"))
    return entries


def hold_machine_notes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The four notes doctor reads from the machine itself, held at "nothing found".

    The scratch disk, what dev-org keeps aside, engine processes left in an
    ended delivery and unwritten lessons come from this machine, not from
    the story; read for real, a full disk or a stray process adds a note and
    the story's "1 note" fails on one machine while CI passes (t-GH-1991).
    """
    for reader in ("_check_scratch_disk", "_kept_note", "_leftover_process_note", "backup_note"):
        monkeypatch.setattr(doctor_module, reader, lambda: None)
    monkeypatch.setattr(lessons_module, "doctor_note", lambda _repo, _run: None)


@pytest.fixture(autouse=True)
def story_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The story at a fixed moment: board, log, engine, hub and clock held."""
    hold_story(monkeypatch)


def hold_story(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold the story's board, log, engine, hub, clock and machine notes."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    for module in (show_gather, transcript_module, doctor_module):
        monkeypatch.setattr(module, "_now", lambda: NOW)
    monkeypatch.setattr(show_gather, "_issue", _story_issue)
    monkeypatch.setattr(show_gather, "_store", object)
    monkeypatch.setattr(show_gather, "_facts", _story_facts)
    monkeypatch.setattr(transcript_module, "_issue", _story_issue)
    monkeypatch.setattr(transcript_module, "_store", object)
    monkeypatch.setattr(transcript_module, "_attempts_of", _story_attempts)
    monkeypatch.setattr(transcript_module, "_session_of", _story_session)
    monkeypatch.setattr(transcript_module, "_entries", _story_entries)
    monkeypatch.setattr(doctor_module, "_rows", _story_rows)
    monkeypatch.setattr(doctor_module, "_version", lambda: "1.0.0")
    monkeypatch.setattr(doctor_module, "_loop_running", lambda: False)
    hold_machine_notes(monkeypatch)
    monkeypatch.setattr(
        doctor_module,
        "generation_report",
        lambda: (
            ["generation   none", "installed    none: this program runs from a development checkout"],
            0,
        ),
    )


def _story_rows() -> list[doctor_module.Row]:
    """The DEL-E2 rows as the story's hub holds them."""
    return _rows()


def _run(command: list[str], capsys: pytest.CaptureFixture[str]) -> list[str]:
    """Run one command through the parser and return its stdout lines."""
    assert cli.main(command) == 0
    return capsys.readouterr().out.splitlines()


def _row_lines(lines: list[str], *labels: str) -> dict[str, list[str]]:
    """The lines of each named row: its own line plus its wrapped continuations."""
    found: dict[str, list[str]] = {}
    for label in labels:
        prefix = f"{label:<9}"
        try:
            start = lines.index(next(line for line in lines if line.startswith(prefix)))
        except StopIteration:
            found[label] = []
            continue
        block = [lines[start]]
        for line in lines[start + 1 :]:
            if line.startswith(" " * 9) and not line.startswith("  dev-org "):
                block.append(line)
            else:
                break
        found[label] = block
    return found


# --------------------------------------------------------------------------
# CLI-R22: show prints the issue, the read line, then the rows in order
# --------------------------------------------------------------------------


def test_show_prints_the_issue_then_the_read_line_then_the_rows_in_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-E4's running issue: the two header lines, then every row in order."""
    lines = _run(["show", "13"], capsys)
    assert lines[0] == "● #13 Prices show two decimals everywhere"
    assert lines[1] == cli_view.read_line(REPO, NOW)
    assert lines[2] == ""
    labels = [line.split()[0] for line in lines[3:] if re.match(r"^\S", line)]
    expected = ["state", "attempt", "used", "cost", "branch", "commits", "checks", "PR", "latest", "you"]
    assert labels == expected


def test_show_rows_hold_the_story_facts(capsys: pytest.CaptureFixture[str]) -> None:
    """Each row shows what the log and the board know, in the page's words."""
    lines = _run(["show", "13"], capsys)
    rows = _row_lines(
        lines, "state", "attempt", "used", "cost", "branch", "commits", "checks", "PR", "latest", "you"
    )
    assert rows["state"][0] == "state    running 9m 58s of 30m, seen 20s ago"
    assert rows["attempt"][0] == "attempt  1, 0 of 3 failed: opencode, deepseek-v4-flash, local"
    assert rows["used"][0] == "used     not reported yet"
    assert rows["branch"][0] == "branch   devorg/13-two-decimal-prices"
    assert rows["checks"][0] == "checks   not run yet"
    assert rows["PR"][0] == "PR       none yet"
    assert rows["latest"][0] == "latest   09:30 edited shop/templates/cart.html (claimed)"
    assert rows["you"][0] == "you      nothing is asked of you"


def test_a_row_with_no_answer_yet_says_so_in_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The page's words for what is not known yet, on an issue with an attempt."""
    bare = show_gather.Facts(
        attempts=(_attempt("running", NOW - timedelta(minutes=2)),),
        attempt_number=2,
        failed=1,
    )
    monkeypatch.setattr(show_gather, "_facts", lambda _store, _number: bare)
    lines = _run(["show", "13"], capsys)
    rows = _row_lines(lines, "attempt", "used", "cost", "branch", "commits", "checks", "PR")
    assert rows["attempt"][0] == "attempt  2, 1 of 3 failed: unknown, unknown, unknown"
    assert rows["used"][0] == "used     not reported yet"
    assert rows["cost"][0] == "cost     not reported yet"
    assert rows["branch"][0] == "branch   unknown"
    assert rows["commits"][0] == "commits  none yet"
    assert rows["checks"][0] == "checks   not run yet"
    assert rows["PR"][0] == "PR       none yet"


def test_show_of_a_waiting_issue_shows_waits_and_ready_and_no_attempt_rows(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-E4's waiting issue: state, waits, ready, you — and nothing else."""
    lines = _run(["show", "14"], capsys)
    assert lines[0] == "… #14 Checkout keeps the cart when the connection drops"
    labels = [line.split()[0] for line in lines[3:] if re.match(r"^\S", line)]
    assert labels == ["state", "waits", "ready", "you"]
    rows = _row_lines(lines, "state", "waits", "ready", "you")
    assert rows["state"][0] == "state    waiting for #12 to merge"
    assert rows["waits"][0] == "waits    ◷ #12 An empty cart says so instead of showing a blank page"
    assert rows["waits"][1] == "         checking 10m 20s: PR #22"
    assert rows["ready"][0] == "ready    2 of 3: marked ready, lists its files; missing: #12 is still open"
    assert rows["you"][0] == "you      nothing is asked of you"


def test_show_of_a_ready_issue_counts_the_gates(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Before the first attempt the ready row says how many gates hold."""
    lines = _run(["show", "17"], capsys)
    labels = [line.split()[0] for line in lines[3:] if re.match(r"^\S", line)]
    assert labels == ["state", "ready", "you"]
    assert lines[4] == "ready    3 of 3: marked ready, lists its files, depends on nothing open"


def test_show_of_a_needs_you_issue_reads_the_question_and_the_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-E6: the question in full, then the command that answers it."""
    lines = _run(["show", "15"], capsys)
    rows = _row_lines(lines, "state", "attempt", "you")
    assert rows["state"][0] == "state    needs you: asked 41m ago"
    assert rows["attempt"][0].endswith("; it stopped to ask")
    assert rows["you"][0] == "you      a question waits for you:"
    question = " ".join(line.strip() for line in rows["you"][1:])
    assert question == FACTS_15.you_asks
    assert '  dev-org answer 15 "<your answer>"' in lines


def test_show_of_a_partial_issue_shows_the_split_above_its_yes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-E5: the proposal is spelled out above the command that accepts it."""
    lines = _run(["show", "16"], capsys)
    rows = _row_lines(lines, "state", "you")
    expected_state = (
        f"state    partial since {cli_view.moment_short(FACTS_16.you_since, now=NOW)}: "
        "out of time, must be split"
    )
    assert rows["state"][0] == expected_state
    assert rows["you"][0] == "you      a split is proposed; read it, then say yes:"
    assert "  dev-org approve 16" in lines
    # The commits row wraps under its own text and keeps every word.
    commits = _row_lines(lines, "commits")["commits"]
    joined = " ".join(line.strip() for line in commits)
    assert joined == f"commits  {FACTS_16.commits}"
    assert rows["you"][1].strip().startswith("#16 keeps criteria 1 and 2")


def test_show_fits_the_narrow_form_and_wraps_its_title(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-E6 at 40 columns: the title wraps two spaces in, no line is wider."""
    monkeypatch.setattr(cli_view, "view_width", lambda **_kwargs: 40)
    lines = _run(["show", "15"], capsys)
    assert lines[0] == "? #15 Choose between card and invoice at"
    assert lines[1] == "  checkout"
    for line in lines:
        assert cli_view.display_width(line) <= 40 or line.startswith("  dev-org ")


def test_show_of_an_unknown_issue_is_the_error_with_exit_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-E13: the error names the issue, the cause and one next step."""
    assert cli.main(["show", "99"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"error: {REPO} has no issue #99" in captured.err
    assert "why:  GitHub knows no issue with that number" in captured.err
    assert "next: dev-org status" in captured.err


def test_show_without_an_issue_number_is_typed_wrongly(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-E13: ``show`` with nothing after it is exit 2."""
    assert cli.main(["show"]) == 2
    assert "show needs an issue number" in capsys.readouterr().err


#: The real issue reader, captured before the story fixture replaces it.
_REAL_ISSUE = show_gather._issue  # noqa: SLF001 - the test pins the real reader against the story's stand-in


def test_show_tells_a_failed_read_apart_from_an_absent_issue(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R8: a reader that failed is not an issue that is absent.

    A rate limit or a lost board must never read as "no such issue": the
    empty read is checked against the repository's own endpoint, and only
    a true absence is the error of CLI-E13.
    """
    monkeypatch.setattr(show_gather, "_issue", _REAL_ISSUE)
    monkeypatch.setattr(show_gather, "_read_one_issue", lambda _repo, _number: None)
    monkeypatch.setattr(show_gather, "_issue_is_known", lambda _repo, _number: True)
    assert cli.main(["show", "13"]) == 3
    captured = capsys.readouterr()
    assert "error: the board cannot be read" in captured.err
    assert "could not be read" in captured.err
    # A true absence is still the error of CLI-E13, with exit 1.
    monkeypatch.setattr(show_gather, "_issue_is_known", lambda _repo, _number: False)
    assert cli.main(["show", "13"]) == 1
    assert f"error: {REPO} has no issue #13" in capsys.readouterr().err


def test_show_is_a_command_of_the_parser(capsys: pytest.CaptureFixture[str]) -> None:
    """``dev-org show`` is reached through the one table, like every command."""
    assert "show" in cli.COMMANDS
    _run(["show", "13"], capsys)


def _no_read(*_args: object, **_kwargs: object) -> None:
    message = "rendering read the board, the log or the clock"
    raise AssertionError(message)


def test_show_renders_gathered_data_without_reading_github(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The renderer writes the page from plain data alone, the same as the command.

    The waiting issue of CLI-E4 is gathered by hand, its blocker included,
    and every reader is set to fail: the page must still come out, line
    for line what ``dev-org show 14`` prints.
    """
    printed = _run(["show", "14"], capsys)
    page = show_gather.Page(now=NOW, width=cli_view.view_width(narrow=False), ascii_marks=False)
    shown = show_gather.Shown(
        issue=ISSUES["14"],
        facts=show_gather.Facts(),
        state="waiting",
        page=page,
        blocker=show_gather.Blocker(number="12", issue=ISSUES["12"], facts=FACTS_12, state="checking"),
    )
    for reader in ("_issue", "_read_one_issue", "_issue_is_known", "_store", "_facts", "_now"):
        monkeypatch.setattr(show_gather, reader, _no_read)
    assert show_render.render(shown) == printed
    # A blocker the board does not know is named by its number alone.
    lost = show_gather.Shown(
        issue=ISSUES["14"],
        facts=show_gather.Facts(),
        state="waiting",
        page=page,
        blocker=show_gather.Blocker("12"),
    )
    assert "waits    #12" in show_render.render(lost)


# --------------------------------------------------------------------------
# CLI-R23: transcript prints the newest five entries of the newest attempt
# --------------------------------------------------------------------------


def test_transcript_prints_the_newest_five_of_the_newest_attempt_oldest_first(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-E7: the header, then the last five entries, oldest first."""
    lines = _run(["transcript", "13"], capsys)
    assert lines[0] == "● #13 Prices show two decimals everywhere"
    assert lines[1] == cli_view.read_line(REPO, NOW)
    assert lines[2] == "attempt 1, as the engine tells it"
    assert lines[3] == "the last 5 of 43 entries; for all of them:"
    assert lines[4] == "  dev-org transcript 13 --all"
    assert lines[5] == ""
    entries = lines[6:]
    assert len(entries) == 5
    story = _story_entries("sess-13")
    visible = [entry for entry in story if entry.kind != "thinks"]
    for entry, line in zip(visible[-5:], entries, strict=True):
        assert line == f"{cli_view.clock(entry.at)} {entry.kind}  {entry.text}"
    assert "entry 40" not in "\n".join(entries)


def test_transcript_header_says_whose_account_it_is(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R19: the header names the attempt and that the engine tells it."""
    lines = _run(["transcript", "13"], capsys)
    assert lines[2] == "attempt 1, as the engine tells it"


def test_transcript_redacts_every_secret(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R23: no password, token, key or connection string; [REDACTED] stands."""
    secrets = (
        "PAYMENT_KEY=sk-live-abcdefghijklmnopqrst pytest tests/test_prices.py",
        "the deploy uses password: hunter2 on the host",
        "psql postgres://admin:s3cret@db.example:5432/shop",  # fixture-password
        "curl -H 'Authorization: Bearer ghp_abcdefghij12345678901234567890'",
        "token=abc123def456ghi789jkl012mno345",
    )
    for secret in secrets:
        assert "[REDACTED]" in redact_strict(secret), secret
    entries = [
        Entry(at=NOW - timedelta(minutes=i), kind="does", text=secret)
        for i, secret in enumerate(secrets, start=1)
    ]
    monkey = pytest.MonkeyPatch()
    monkey.setattr(transcript_module, "_entries", lambda _session_id: entries)
    try:
        assert cli.main(["transcript", "13"]) == 0
        shown = capsys.readouterr().out
    finally:
        monkey.undo()
    assert shown.count("[REDACTED]") >= len(secrets)
    for raw in (
        "sk-live-abcdefghijklmnopqrst",
        "hunter2",
        "s3cret",
        "ghp_abcdefghij12345678901234567890",
        "abc123def456ghi789jkl012mno345",
    ):
        assert raw not in shown


def test_transcript_shows_no_environment_value_and_no_file_content(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R23: an environment value stands as [REDACTED]; a file's content never appears."""

    class FakeStore:
        """The engine's session store as the mapper sees it."""

        def session_exists(self, session_id: str) -> bool:
            return session_id == "sess-13"

        def session_title(self, session_id: str) -> str | None:
            return "Attempt 1" if session_id == "sess-13" else None

        def messages(self, session_id: str) -> list[dict[str, object]]:
            if session_id != "sess-13":
                return []
            return [
                {
                    "id": "m1",
                    "type": "user",
                    "data": json.dumps(
                        {"text": "Start task t-GH-13. Fix the prices.", "time": {"created": 1000}}
                    ),
                },
                {
                    "id": "m2",
                    "type": "assistant",
                    "data": json.dumps({"time": {"created": 2000}}),
                },
            ]

        def parts(self, session_id: str) -> list[dict[str, object]]:
            if session_id != "sess-13":
                return []
            return [
                {
                    "message_id": "m2",
                    "type": "text",
                    "data": json.dumps({"type": "text", "text": "The cart page formats prices itself."}),
                },
                {
                    "message_id": "m2",
                    "type": "reasoning",
                    "data": json.dumps({"type": "reasoning", "text": "Let me check the rounding."}),
                },
                {
                    "message_id": "m2",
                    "type": "tool",
                    "data": json.dumps(
                        {
                            "type": "tool",
                            "name": "edit",
                            "state": {
                                "status": "completed",
                                "input": {
                                    "path": "shop/templates/cart.html",
                                    "newString": "FILE CONTENT MUST NOT SHOW",
                                },
                                "content": [{"type": "text", "text": "FILE OUTPUT MUST NOT SHOW"}],
                            },
                        }
                    ),
                },
            ]

    entries = transcript_entries(FakeStore(), "sess-13")
    shown = "\n".join(entry.text for entry in entries)
    assert "FILE CONTENT MUST NOT SHOW" not in shown
    assert "FILE OUTPUT MUST NOT SHOW" not in shown
    kinds = [entry.kind for entry in entries]
    assert kinds == ["asked", "says", "thinks", "does"]
    does = next(entry for entry in entries if entry.kind == "does")
    assert does.text == "edit shop/templates/cart.html"

    monkey = pytest.MonkeyPatch()
    monkey.setattr(transcript_module, "_entries", lambda _session_id: entries)
    try:
        assert cli.main(["transcript", "13"]) == 0
        out = capsys.readouterr().out
    finally:
        monkey.undo()
    assert "FILE CONTENT MUST NOT SHOW" not in out
    assert "does  edit shop/templates/cart.html" in out


def test_transcript_all_prints_every_entry_and_adds_the_reasoning(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R23: --all shows every entry; the header's count leaves the reasoning out."""
    lines = _run(["transcript", "13", "--all"], capsys)
    assert lines[0] == "● #13 Prices show two decimals everywhere"
    assert lines[1] == cli_view.read_line(REPO, NOW)
    assert lines[2] == "attempt 1, as the engine tells it"
    assert lines[3] == ""
    entries = lines[4:]
    assert len(entries) == 46
    assert any("reasoning about step" in line for line in entries)
    assert any(line.split(None, 2)[-1] == "entry 0" for line in entries)


def test_transcript_of_an_issue_with_no_attempt_says_so_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-E13: a true "there is nothing" is a line on stdout with exit 0."""
    monkeypatch.setattr(transcript_module, "_attempts_of", lambda _store, _number: [])
    assert cli.main(["transcript", "17"]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "no transcript for #17: no attempt has started"
    assert captured.err == ""


def test_transcript_of_an_attempt_with_no_session_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The attempt ran but no engine session was recorded: still a true nothing."""
    monkeypatch.setattr(transcript_module, "_session_of", lambda _store, _number, _attempt: None)
    assert cli.main(["transcript", "13"]) == 0
    assert "no transcript for #13" in capsys.readouterr().out


def test_transcript_of_a_named_attempt_that_is_not_there_is_told(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI-R28: allowed, but not possible in the present state: exit 1."""
    assert cli.main(["transcript", "13", "--attempt", "2"]) == 1
    captured = capsys.readouterr()
    assert "error: #13 has no attempt 2" in captured.err
    assert "#13 has 1 attempt" in captured.err
    assert "next: dev-org transcript 13" in captured.err


def test_transcript_of_an_unknown_issue_is_the_error_with_exit_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The same error as show: the issue does not exist."""
    assert cli.main(["transcript", "99"]) == 1
    assert f"error: {REPO} has no issue #99" in capsys.readouterr().err


def test_transcript_reads_only_the_attempt_own_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R23: no other project's transcript — the read is the attempt's own session."""
    seen: list[str] = []

    def _record(session_id: str) -> list:
        seen.append(session_id)
        return [Entry(at=NOW - timedelta(minutes=1), kind="says", text="done")]

    monkeypatch.setattr(transcript_module, "_entries", _record)
    assert cli.main(["transcript", "13"]) == 0
    capsys.readouterr()
    # The one session read is the one the issue's own attempt recorded.
    assert seen == ["sess-13"]


def test_transcript_is_a_command_of_the_parser(capsys: pytest.CaptureFixture[str]) -> None:
    """``dev-org transcript`` is reached through the one table."""
    assert "transcript" in cli.COMMANDS
    _run(["transcript", "13"], capsys)


# --------------------------------------------------------------------------
# CLI-R24 and DEL-R32: doctor makes the checks DEL-E2 names, one row each
# --------------------------------------------------------------------------


def test_doctor_makes_the_checks_del_e2_names_in_their_order(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One row per check, in DEL-E2 order, then the note, then the generations."""
    lines = _run(["doctor"], capsys)
    assert lines[0] == "all 14 in place, 1 note"
    assert lines[1] == f"{REPO}, checked {cli_view.clock(NOW)} {cli_view.zone_name(NOW)}"
    assert lines[2] == ""
    names = [
        match.group(1) for line in lines[3:] if (match := re.match(r"^  ([a-z]+)\s+(ok|note|MISSING)", line))
    ]
    assert names == [name for name, _ in ROWS_ALL_OK] + ["isolation"]


def test_doctor_rows_hold_name_state_and_found_in_the_page_columns(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The state column is as wide as the widest state shown, plus two."""
    lines = _run(["doctor"], capsys)
    assert "  program     ok    version 1.0.0, installed, not a development checkout" in lines
    assert "  leftovers   ok    nothing dev-org made is left without a delivery" in lines
    # The note wraps under its own text at the row's text column (2+12+6).
    assert "  isolation   note  the engine runs as your user, with no container." in lines
    assert "                    This is an accepted risk for this generation." in lines


def test_doctor_exits_zero_when_nothing_required_is_missing() -> None:
    """DEL-R32: everything in place is exit 0."""
    assert cli.main(["doctor"]) == 0


def test_doctor_counts_and_exits_one_when_a_required_check_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-E20: the missing row names the thing and the way to fix it, last."""
    missing = doctor_module.Row(
        name="model",
        state="MISSING",
        found="deepseek-v4-flash refuses: no credit left",
        fix="add credit at the provider, then:",
        command="dev-org start",
    )
    monkeypatch.setattr(doctor_module, "_rows", lambda: _rows(model=missing))
    assert cli.main(["doctor"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "1 of 14 missing: model, 1 note"
    # The state column is now as wide as MISSING plus two.
    assert "  model       MISSING  deepseek-v4-flash refuses: no credit left" in lines
    assert "                       add credit at the provider, then:" in lines
    assert "  dev-org start" in lines
    # The missing check is last in doctor, after the note.
    isolation = next(i for i, line in enumerate(lines) if line.startswith("  isolation "))
    model = next(i for i, line in enumerate(lines) if line.startswith("  model "))
    assert model > isolation


def test_doctor_exits_zero_when_only_a_non_required_check_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """DEL-R32: log, tmux and leftovers are not required for a delivery."""
    down = doctor_module.Row(name="log", state="MISSING", found="the log store cannot be reached")
    monkeypatch.setattr(doctor_module, "_rows", lambda: _rows(log=down))
    assert cli.main(["doctor"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "1 of 14 missing: log, 1 note"


def test_doctor_never_exits_three_when_a_source_is_down(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R24: a source that is down is a finding, so doctor never exits 3."""
    down = doctor_module.Row(name="github", state="MISSING", found="GitHub cannot be reached")
    monkeypatch.setattr(doctor_module, "_rows", lambda: _rows(github=down))
    assert cli.main(["doctor"]) == 1
    assert "1 of 14 missing: github, 1 note" in capsys.readouterr().out.splitlines()[0]


def test_doctor_prints_the_generation_lines_after_a_blank_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GEN-R38: the two generation lines follow, outside the 14 checks."""
    lines = _run(["doctor"], capsys)
    gen = next(i for i, line in enumerate(lines) if line.startswith("generation "))
    assert lines[gen - 1] == ""
    assert lines[gen] == "generation   none"
    assert lines[gen + 1] == "installed    none: this program runs from a development checkout"


def test_doctor_says_how_to_start_the_loop_when_it_is_not_running(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """DEL-E2: the loop not running, the way to start it follows the generations."""
    lines = _run(["doctor"], capsys)
    assert lines[-3:] == ["", "start the loop with:", "  dev-org start"]
    monkeypatch.setattr(doctor_module, "_loop_running", lambda: True)
    lines = _run(["doctor"], capsys)
    assert "start the loop with:" not in lines


def test_doctor_is_a_command_of_the_parser(capsys: pytest.CaptureFixture[str]) -> None:
    """``dev-org doctor`` is reached through the one table."""
    assert "doctor" in cli.COMMANDS
    _run(["doctor"], capsys)


# --------------------------------------------------------------------------
# t-GH-607: the delivery lane, where it runs, and its PR (follow and status)
# --------------------------------------------------------------------------


def _event(
    event_type: str,
    task_id: str,
    attempt_id: str,
    payload: dict[str, object],
    at: datetime,
) -> dev_org_models_Event:
    """One durable event with a payload, for the follow lane tests."""
    return dev_org_models_Event(
        id=f"{event_type}-{task_id}-{at.timestamp()}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt_id,
        source="opencode",
        occurred_at=at,
        recorded_at=at,
        payload=payload,
    )


def test_follow_names_each_of_two_lanes_across_picked_progress_and_pr() -> None:
    """Two lanes each read as the same lane on pick, progress and the PR.

    t-GH-607: the follow stream must name the lane on every line of an active
    delivery, not only at pick and completion, so the operator sees who is
    doing what and where in one glance.
    """
    base = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    at = lambda s: base + timedelta(seconds=s)  # noqa: E731
    events = [
        _event("loop.picked", "t-GH-1", "a-t-GH-1-x", {"external_id": "GH-1", "lane": "a"}, at(0)),
        _event("loop.picked", "t-GH-2", "a-t-GH-2-y", {"external_id": "GH-2", "lane": "b"}, at(1)),
        _event("session.started", "t-GH-1", "a-t-GH-1-x", {"model": "engy/m1", "node": "local"}, at(2)),
        _event("session.started", "t-GH-2", "a-t-GH-2-y", {"model": "targon/m2", "node": "targon"}, at(3)),
        _event("task.progress", "t-GH-1", "a-t-GH-1-x", {"files": ["a.py"], "files_changed": 1}, at(4)),
        _event("task.progress", "t-GH-2", "a-t-GH-2-y", {"files": ["b.py"], "files_changed": 1}, at(5)),
        _event("pr.opened", "t-GH-1", "a-t-GH-1-x", {"pr": 41, "branch": "devorg-t-GH-1"}, at(6)),
    ]
    lines = follow_steps._render_follow_lines(events)  # noqa: SLF001
    joined = "\n".join(lines)
    a_rows = [line for line in lines if "task=t-GH-1" in line]
    b_rows = [line for line in lines if "task=t-GH-2" in line]
    # Every row of delivery 1 names lane a, node local, model and its PR.
    assert a_rows
    assert all("lane=a" in line for line in a_rows)
    assert "node=local" in joined
    assert "model=engy/m1" in joined
    # Every row of delivery 2 names lane b and the targon node.
    assert b_rows
    assert all("lane=b" in line for line in b_rows)
    assert "node=targon" in joined
    assert "model=targon/m2" in joined
    # The PR is shown on the follow stream (once its row appears).
    assert any("pr=#41" in row for row in lines)


def test_follow_names_a_single_lane_run_one_named_lane() -> None:
    """A single-lane run still reads as one named lane (t-GH-607)."""
    base = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    at = lambda s: base + timedelta(seconds=s)  # noqa: E731
    events = [
        _event("loop.picked", "t-GH-1", "a-t-GH-1-x", {"external_id": "GH-1", "lane": "a"}, at(0)),
        _event("task.progress", "t-GH-1", "a-t-GH-1-x", {"files": [], "files_changed": 0}, at(5)),
        _event(
            "loop.delivered",
            "t-GH-1",
            "a-t-GH-1-x",
            {"external_id": "GH-1", "lane": "a", "result": "ok"},
            at(20),
        ),
    ]
    lines = follow_steps._render_follow_lines(events)  # noqa: SLF001
    rows = [line for line in lines if "task=t-GH-1" in line]
    assert rows
    assert all("lane=a" in line for line in rows)


def test_follow_live_watch_keeps_the_lane_across_refresh_batches() -> None:
    """A task.progress in a later refresh still names its lane, node and model.

    t-GH-607: a live ``--watch`` fetches only the events after its cursor, so a
    ``task.progress`` can arrive in a refresh whose ``loop.picked`` and
    ``session.started`` were already consumed in an earlier one. The watch
    remembers the delivery context across batches so every line of an active
    delivery names the lane (criterion: never ``lane=-`` while the delivery
    runs). Also proves the delivered leg stays named when the close arrives in
    a later batch than the progress it follows.
    """
    base = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    at = lambda s: base + timedelta(seconds=s)  # noqa: E731
    state = follow_watch._FollowWatchState()  # noqa: SLF001 - the live-view helper under test
    # Refresh 1 consumes the pick and the session start.
    first = [
        _event("loop.picked", "t-GH-1", "a-t-GH-1-x", {"external_id": "GH-1", "lane": "a"}, at(0)),
        _event("session.started", "t-GH-1", "a-t-GH-1-x", {"model": "engy/m1", "node": "local"}, at(2)),
    ]
    follow_watch._merge_follow_context(state, first)  # noqa: SLF001
    # Refresh 2 sees only a task.progress; its pick is not in the batch.
    progress = [
        _event("task.progress", "t-GH-1", "a-t-GH-1-x", {"files": ["a.py"], "files_changed": 1}, at(5))
    ]
    lines = follow_steps._render_follow_lines(progress, prior=state.lanes)  # noqa: SLF001
    row = next(line for line in lines if "task.progress" in line)
    assert "lane=a" in row
    assert "node=local" in row
    assert "model=engy/m1" in row
    assert "lane=-" not in row
    # Refresh 3: the close arrives alone; it still names the lane it closed.
    follow_watch._merge_follow_context(state, progress)  # noqa: SLF001
    delivered = [
        _event(
            "loop.delivered",
            "t-GH-1",
            "a-t-GH-1-x",
            {"external_id": "GH-1", "lane": "a", "result": "ok"},
            at(20),
        )
    ]
    lines = follow_steps._render_follow_lines(delivered, prior=state.lanes)  # noqa: SLF001
    assert any("lane=a" in line and "loop.delivered" in line for line in lines)
    # The close frees the lane for a later, possibly restarted, run.
    assert "t-GH-1" not in state.lanes


def test_follow_shows_a_progress_row_before_the_pr_as_no_pr_yet() -> None:
    """Before the PR opens the row is 'no PR yet', not a stale PR number."""
    base = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    at = lambda s: base + timedelta(seconds=s)  # noqa: E731
    events = [
        _event("loop.picked", "t-GH-1", "a-t-GH-1-x", {"external_id": "GH-1", "lane": "a"}, at(0)),
        _event("task.progress", "t-GH-1", "a-t-GH-1-x", {"files": ["a.py"], "files_changed": 1}, at(5)),
    ]
    lines = follow_steps._render_follow_lines(events)  # noqa: SLF001
    progress = next(line for line in lines if "task.progress" in line)
    assert "pr=" not in progress


def test_status_excludes_a_stale_session_left_by_a_restart_from_running() -> None:
    """A stale session from a dead loop is not counted as a running lane.

    t-GH-607 regression: two real lanes were reported as ``running 19 of 2``
    because restart cycles left abandoned ``running`` attempts counted next to
    the lanes. A session whose newest lifecycle marker is a close is shown as
    stale, not as a lane.
    """
    from dev_org.commands import status as status_module  # noqa: PLC0415

    base = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    at = lambda s: base + timedelta(seconds=s)  # noqa: E731
    # A live lane: newest marker is an open (session.started).
    live = dev_org_models_Attempt(
        id="a-t-GH-1-x", task_id="t-GH-1", status="running", started_at=base, ended_at=None
    )
    # A ghost: a restart left the attempt "running" but the log's newest
    # lifecycle marker closed it (a loop.delivered follows the pick).
    ghost = dev_org_models_Attempt(
        id="a-t-GH-9-y", task_id="t-GH-9", status="running", started_at=base, ended_at=None
    )

    class FakeStore:
        def __init__(self, events_by_attempt: dict[str, list[object]]) -> None:
            self._events = events_by_attempt

        def events_for_attempt(self, attempt_id: object) -> list[object]:
            return self._events.get(str(attempt_id), [])

    store = FakeStore(
        {
            "a-t-GH-1-x": [
                _event(
                    "session.started",
                    "t-GH-1",
                    "a-t-GH-1-x",
                    {"model": "engy/m1", "node": "local"},
                    at(0),
                ),
            ],
            "a-t-GH-9-y": [
                _event("loop.picked", "t-GH-9", "a-t-GH-9-y", {"external_id": "GH-9", "lane": "a"}, at(0)),
                _event(
                    "loop.delivered",
                    "t-GH-9",
                    "a-t-GH-9-y",
                    {"external_id": "GH-9", "lane": "a", "result": "ok"},
                    at(40),
                ),
            ],
        }
    )
    live_facts = status_module._lane_facts(store, live)  # noqa: SLF001
    ghost_facts = status_module._lane_facts(store, ghost)  # noqa: SLF001
    assert live_facts[0] is True
    assert ghost_facts[0] is False  # closed by loop.delivered, so not a live lane
    # The live lane's "where it runs" facts read back: lane, agent, node, model.
    # The session.started event here carries no lane, so lane and model/node come
    # from that event's payload and the agent from its source (t-GH-607).
    assert live_facts[2] == "opencode"  # the agent, from session.started's source
    assert live_facts[3] == "local"  # node
    assert live_facts[4] == "engy/m1"  # model


def test_status_running_line_names_the_lane_agent_node_model_and_pr() -> None:
    """A running delivery's line two names where it runs and its PR (t-GH-607)."""
    from dev_org.commands import status as status_module  # noqa: PLC0415

    base = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    line = status_module._in_flight_line(  # noqa: SLF001
        SimpleNamespace(started_at=base, ended_at=None),
        "running",
        now=base + timedelta(minutes=2),
        lane="a",
        agent="opencode",
        node="local",
        model="engy/deepseek-v4-flash-0731",
        pr="41",
    )
    assert line.startswith("running ")
    assert "lane a" in line
    assert "opencode" in line
    assert "local" in line
    assert "engy/deepseek-v4-flash-0731" in line
    assert "PR #41" in line


#: The real fact reader, which the story's fixture replaces in every other test.
_REAL_FACTS = vars(show_gather)["_facts"]


def test_the_facts_are_read_through_the_shown_records_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """A double with only the issue, attempt and event records gives the attempt rows (issue #3466)."""
    # The needs-you reading fetches the live issue; a blank shell keeps the
    # records-only proof off the real GitHub (issue #4809).
    monkeypatch.setattr(show_gather, "_issue_of", lambda _number: None)
    records = IssueRecordsOnly()
    records.save_task(dev_org_models_Task(id="t-GH-13", organization_id="o", project_id="p", title="13"))
    start = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    for name, status, minutes in (("a-1", "failed", 0), ("a-2", "running", 20)):
        attempt = dev_org_models_Attempt(
            id=name, task_id="t-GH-13", status=status, started_at=start + timedelta(minutes=minutes)
        )
        records.save_attempt(attempt)
    facts = _REAL_FACTS(records, "13")
    assert (facts.attempt_number, facts.failed) == (2, 1)
    assert facts.attempts[-1].id == "a-2"
