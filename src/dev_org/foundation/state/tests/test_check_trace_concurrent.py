"""Concurrent checks never cut the operator's trace short (issue #2076)."""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING

from dev_org.foundation.state import trace_file

if TYPE_CHECKING:
    import pathlib


def _rows(trace: pathlib.Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def test_each_check_backs_up_to_a_name_of_its_own(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text('{"n": 0}\n', encoding="utf-8")
    first, second = trace_file.back_up(trace), trace_file.back_up(trace)
    assert first != second
    assert first.read_text() == second.read_text() == trace.read_text()


def test_concurrent_merges_while_rows_are_appended_lose_no_row(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps({"seed": i}) + "\n" for i in range(2000)), encoding="utf-8")
    checks, appenders, per_appender = 6, 4, 200
    start = threading.Barrier(checks + appenders)

    def check() -> None:
        start.wait()
        backup = trace_file.back_up(trace)
        trace_file.merge_back(backup, trace)

    def append(who: int) -> None:
        start.wait()
        for i in range(per_appender):
            trace_file.append_record(trace, {"who": who, "i": i})

    threads = [threading.Thread(target=check) for _ in range(checks)]
    threads += [threading.Thread(target=append, args=(w,)) for w in range(appenders)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    rows = _rows(trace)
    assert {r["seed"] for r in rows if "seed" in r} == set(range(2000))
    appended = {(r["who"], r["i"]) for r in rows if "who" in r}
    assert appended == {(w, i) for w in range(appenders) for i in range(per_appender)}
    assert not any(r.get("event_type") == "trace.shrank" for r in rows)
    assert not list(tmp_path.glob("follow.jsonl.check-bak.*"))
    assert not list(tmp_path.glob("*.tmp"))


def test_a_trace_shorter_than_its_backup_is_journalled_and_the_backup_kept(
    tmp_path: pathlib.Path,
) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps({"n": i}) + "\n" for i in range(10)), encoding="utf-8")
    backup = trace_file.back_up(trace)
    trace.write_text("".join(json.dumps({"n": i}) + "\n" for i in range(4)), encoding="utf-8")

    trace_file.merge_back(backup, trace)

    rows = _rows(trace)
    assert [r["n"] for r in rows if "n" in r] == list(range(10))
    shrank = [r for r in rows if r.get("event_type") == "trace.shrank"]
    assert len(shrank) == 1
    assert shrank[0]["payload"] == {"backup_rows": 10, "trace_rows": 4, "backup": str(backup)}
    assert backup.exists()
