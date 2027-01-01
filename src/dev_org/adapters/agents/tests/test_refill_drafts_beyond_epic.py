"""Issue #1544: the refill drafts new slices when an epic's own list is done.

On 18 December the refill's engine drafted only slices an epic already
listed, all done on main, so nothing was filed. These tests show the source
asking again beyond the epic's list, the refill counting as free exactly
what the select could pick, and the refill running even when a pick is made.
"""

from __future__ import annotations

import json

from dev_org.adapters.agents.refill_source import RefillSource, RefillStep, remaining_modules
from dev_org.entries.commands.work.refill_wiring import hotspots_of, refilling
from dev_org.model.backlog.backlog_refill import REFILL_EVENT, Candidate, free_ready
from dev_org.model.backlog.refill_hotspots import Hotspot
from dev_org.model.board.board import BoardIssue, select

MODULE_MAP = """| Module | Folder | Responsibility | May use | Tests |
|---|---|---|---|---|
| log | src/dev_org/core/observe/log/log/ | Stores the journal's records. | state | test_log.py |
| views | src/dev_org/core/observe/views/views/ | Renders the log and the tmux windows. | log | test_tmux.py |
| report | src/dev_org/core/observe/report/report/ | Builds the iteration report. | log | test_report.py |
"""
ON_MAIN = {
    "src/dev_org/core/observe/log/log/",
    "src/dev_org/core/observe/log/log",
    "src/dev_org/model/names/branches.py",
}


def body(path: str, depends: str = "- nothing") -> str:
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n{depends}\n"
    )


def draft(title: str, creates: str) -> dict[str, object]:
    return {"epic": 7, "title": title, "priority": 2, "creates": [creates], "body": body(creates)}


def answer(*drafts: dict[str, object]) -> str:
    return "```json\n" + json.dumps(list(drafts)) + "\n```"


class Engine:
    """A fake engine: the first answer redrafts the epic's done list, the next goes beyond it."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if len(self.prompts) == 1:
            return answer(
                draft("S0 branch names", "src/dev_org/model/names/branches.py"),
                draft("L1 log", "src/dev_org/core/observe/log/log/"),
            )
        return answer(
            draft("S0 branch names", "src/dev_org/model/names/branches.py"),
            draft("V1 views into a folder", "src/dev_org/core/observe/views/views/"),
            draft("R1 report into a folder", "src/dev_org/core/observe/report/report/"),
        )


def epic() -> BoardIssue:
    listed = "Split the large files.\n\n- [x] #10 S0 branch names\n- [x] #11 L1 log\n"
    return BoardIssue("7", "Module split", labels=frozenset({"type:epic"}), body=listed)


def ready(
    number: str,
    path: str,
    *,
    extra_labels: frozenset[str] = frozenset(),
    has_open_pr: bool = False,
    dependencies: dict[str, str] | None = None,
) -> BoardIssue:
    return BoardIssue(
        number,
        f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}) | extra_labels,
        has_open_pr=has_open_pr,
        body=body(path),
        dependencies=dependencies or {},
    )


def test_remaining_modules_names_only_the_folders_main_lacks() -> None:
    lines = remaining_modules(MODULE_MAP, ON_MAIN.__contains__)
    assert [line.split(" ")[1] for line in lines] == ["views", "report"]


def test_a_done_epic_list_still_files_new_slices_beyond_it() -> None:
    engine = Engine()
    source = RefillSource(ask=engine, module_map=lambda: MODULE_MAP, exists_on_main=ON_MAIN.__contains__)
    filed: list[Candidate] = []
    events: list[tuple[str, dict[str, object]]] = []

    def file_issue(candidate: Candidate) -> str:
        filed.append(candidate)
        return str(200 + len(filed))

    step = RefillStep(
        source=source, file_issue=file_issue, emit=lambda k, p: events.append((k, p)), lanes=lambda: 2
    )
    numbers = step([epic()])

    assert numbers == ["201", "202"]
    assert [c.title for c in filed] == ["V1 views into a folder", "R1 report into a folder"]
    beyond = engine.prompts[1]
    assert "S0 branch names" in beyond
    assert "views (src/dev_org/core/observe/views/views/)" in beyond
    assert "log (src/dev_org/core/observe/log/log/)" not in beyond
    kind, payload = events[-1]
    assert kind == REFILL_EVENT
    done = payload["already_done"]
    assert isinstance(done, list)
    assert {d["title"] for d in done} == {"S0 branch names", "L1 log"}


def test_the_engine_is_asked_once_when_the_first_draft_holds_new_work() -> None:
    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return answer(draft("V1 views into a folder", "src/dev_org/core/observe/views/views/"))

    drafted = RefillSource(ask=ask, module_map=lambda: MODULE_MAP, exists_on_main=ON_MAIN.__contains__)(
        [epic()]
    )
    assert len(prompts) == 1
    assert [c.title for c in drafted.candidates] == ["V1 views into a folder"]


def board() -> list[BoardIssue]:
    return [
        epic(),
        ready("1", "src/a.py"),
        ready("2", "src/b.py", has_open_pr=True),
        ready("3", "src/c.py", dependencies={"1": "open"}),
        ready("4", "src/busy.py"),
        ready("5", "src/e.py", extra_labels=frozenset({"needs:human"})),
        BoardIssue("6", "not ready", labels=frozenset({"type:delivery", "prio:2"}), body=body("src/f.py")),
        ready("8", "src/g.py"),
    ]


def selectable(issues: list[BoardIssue], running: list[frozenset[str]]) -> set[str]:
    """Every issue the select would pick, one after another, on this board."""
    left, picked = list(issues), set()
    while (chosen := select(left, running_files=running)) is not None:
        picked.add(chosen.external_id)
        left = [issue for issue in left if issue is not chosen]
    return picked


def test_the_refill_counts_as_free_exactly_what_the_select_could_pick() -> None:
    running = [frozenset({"src/busy.py"})]
    free = {issue.external_id for issue in free_ready(board(), {"src/busy.py"})}
    assert free == selectable(board(), running)
    assert free == {"1", "8"}


def test_the_refill_looks_even_when_the_select_picks_something() -> None:
    seen: list[tuple[list[str], list[str]]] = []

    def step(issues: list[BoardIssue], files: list[str]) -> None:
        seen.append(([i.external_id for i in issues], files))

    chosen = refilling(select, step)(board(), running_files=[frozenset({"src/busy.py"})])

    assert chosen is not None
    assert chosen.external_id == "1"
    assert seen == [([i.external_id for i in board()], ["src/a.py", "src/busy.py"])]
    # The pick is about to run, so the refill no longer counts it as free.
    assert {i.external_id for i in free_ready(board(), seen[0][1])} == {"8"}


HOT = Hotspot(
    "agents",
    (
        ("src/dev_org/adapters/agents/session_history.py", "render", 16),
        ("src/dev_org/adapters/agents/session_history.py", "_parts", 12),
    ),
)
BUSY_HOT = Hotspot("attempts", (("src/a.py", "_seamed_issues", 13),))


def test_a_dry_epic_files_a_cleanup_for_the_one_free_hotspot() -> None:
    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return answer(draft("L1 log", "src/dev_org/core/observe/log/log/"))  # done on main, twice

    source = RefillSource(
        ask=ask,
        module_map=lambda: MODULE_MAP,
        exists_on_main=ON_MAIN.__contains__,
        hotspots=lambda: [BUSY_HOT, HOT],
    )
    filed: list[Candidate] = []
    events: list[tuple[str, dict[str, object]]] = []

    def file_issue(candidate: Candidate) -> str:
        filed.append(candidate)
        return str(300 + len(filed))

    step = RefillStep(
        source=source, file_issue=file_issue, emit=lambda k, p: events.append((k, p)), lanes=lambda: 2
    )
    assert step([epic(), ready("1", "src/a.py")]) == ["301"]

    assert "agents: `render` (16) in src/dev_org/adapters/agents/session_history.py" in prompts[0]
    (cleanup,) = filed
    assert cleanup.title == "Clean up the complex functions in agents"
    assert "`render` (16)" in cleanup.body
    assert "`_parts` (12)" in cleanup.body
    assert "behaviour is unchanged" in cleanup.body
    assert "A test pins that behaviour" in cleanup.body
    assert cleanup.files == frozenset({"src/dev_org/adapters/agents/session_history.py"})
    kind, payload = events[-1]
    assert kind == REFILL_EVENT
    assert payload["from_hotspots"] == [cleanup.title]


def test_no_cleanup_when_the_epics_fill_the_stock() -> None:
    def ask(_: str) -> str:
        return answer(
            draft("V1 views into a folder", "src/dev_org/core/observe/views/views/"),
            draft("R1 report into a folder", "src/dev_org/core/observe/report/report/"),
        )

    source = RefillSource(
        ask=ask, module_map=lambda: MODULE_MAP, exists_on_main=ON_MAIN.__contains__, hotspots=lambda: [HOT]
    )
    events: list[tuple[str, dict[str, object]]] = []
    step = RefillStep(source=source, file_issue=str, emit=lambda k, p: events.append((k, p)), lanes=lambda: 1)
    step([epic()])
    filed = events[-1][1]["filed"]
    assert isinstance(filed, list)
    assert [f["title"] for f in filed] == ["V1 views into a folder", "R1 report into a folder"]
    assert events[-1][1]["from_hotspots"] == []


def test_the_kept_quality_document_becomes_the_refills_hotspot_list() -> None:
    doc = {
        "modules": [
            {"module": "quiet", "changes": 0, "over_10": 0, "complex": {"over_10": []}},
            {
                "module": "adapters.agents",
                "changes": 4,
                "over_10": 1,
                "complex": {
                    "over_10": [{"function": "adapters/agents/session_history.py:render", "complexity": 16}]
                },
            },
        ]
    }
    assert hotspots_of(doc) == [
        Hotspot("adapters.agents", (("src/dev_org/adapters/agents/session_history.py", "render", 16),))
    ]
    assert hotspots_of(None) == []


class Paced:
    """A refill step on a hand-set clock, counting how often the engine is asked (issue #2415)."""

    def __init__(self, answers: list[str]) -> None:
        self.answers = answers
        self.asked = 0
        self.now = 0.0
        self.events: list[tuple[str, dict[str, object]]] = []
        source = RefillSource(
            ask=self.ask, module_map=lambda: MODULE_MAP, exists_on_main=ON_MAIN.__contains__
        )
        self.step = RefillStep(
            source=source,
            file_issue=lambda c: f"#{c.title}",
            emit=lambda k, p: self.events.append((k, p)),
            lanes=lambda: 2,
            clock=lambda: self.now,
            wall=lambda: 1_797_847_440.0 + self.now,  # 21.12.2026 10.04 UTC
        )

    def ask(self, _: str) -> str:
        self.asked += 1
        return self.answers[min(self.asked, len(self.answers)) - 1]

    def look_at(self, now: float, board: list[BoardIssue]) -> int:
        """Look at the board at ``now``; return how often the engine has been asked so far."""
        self.now = now
        self.step(board)
        return self.asked


NEW = answer(draft("V1 views into a folder", "src/dev_org/core/observe/views/views/"))
DONE = answer(draft("L1 log", "src/dev_org/core/observe/log/log/"))


def test_a_draft_that_filed_waits_five_minutes_and_an_empty_one_half_an_hour() -> None:
    paced = Paced([NEW, DONE])
    assert paced.look_at(0, [epic()]) == 1
    kind, payload = paced.events[-1]
    assert kind == REFILL_EVENT
    assert (payload["pause"], payload["pause_s"]) == ("after_filing", 300)
    assert payload["next_draft_at"] == "2026-12-21T10:09:00+00:00"
    assert paced.look_at(299, [epic()]) == 1  # the short pause has not run out
    # Filed, and no free ready issue: drafts again. Every slice is on main, so the
    # engine is asked twice (once beyond the epic's list) and nothing is filed.
    assert paced.look_at(300, [epic()]) == 3
    _, payload = paced.events[-1]
    assert payload["filed"] == []
    assert (payload["pause"], payload["pause_s"]) == ("empty", 1800)
    assert payload["next_draft_at"] == "2026-12-21T10:39:00+00:00"
    assert paced.look_at(300 + 1799, [epic()]) == 3
    assert paced.look_at(300 + 1800, [epic()]) == 5


def test_after_filing_the_full_pause_holds_while_the_free_stock_covers_the_lanes() -> None:
    paced = Paced([NEW])
    assert paced.look_at(0, [epic()]) == 1
    stocked = [epic(), ready("1", "src/a.py"), ready("2", "src/b.py")]  # two free, two lanes, short of four
    assert paced.look_at(300, stocked) == 1
    assert paced.look_at(1799, stocked) == 1
    assert paced.look_at(1800, stocked) == 2
