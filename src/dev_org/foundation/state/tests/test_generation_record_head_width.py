"""A generation record's head and its asks fit 40 columns (GEN-R7).

A head text that does not fit is cut after its last whole word and ends in
an ellipsis, as the iteration's report cuts its own (issue #6094). An ask
and the lines under it are wrapped at words instead, so nothing is lost.
"""

from __future__ import annotations

from dev_org.foundation.state.generation_record import text as record

_HEAD_WIDTH = 40
_BIG = 123_456_789
_LONG = "the-very-long-project-name-of-an-operator/with/a/deep/checkout"


def _row(tier: str, verdict: str) -> dict[str, object]:
    """One scorecard row whose counts are far larger than a head expects."""
    return {
        "tier": tier,
        "measure": f"a measure with a very long name, {_LONG}",
        "parent": [_BIG * 9, _BIG * 9],
        "candidate": [_BIG, _BIG * 9],
        "verdict": verdict,
    }


def _long_twin(verdict: str) -> dict[str, object]:
    """A twin whose every head text is longer than the head can hold."""
    return {
        "schema": record.SCHEMA,
        "generation": _BIG,
        "verdict": verdict,
        "written_at": "2027-02-03T08:31:00+00:00",
        "written_by_generation": _BIG,
        "written_from": _LONG,
        "scorecard": [
            _row("must_not_lose", "lost"),
            _row("must_not_get_worse", "worse"),
            _row("builder_test", "kept"),
        ],
        "needs_you": [_ask(n) for n in range(12)],
    }


def _ask(number: int) -> dict[str, object]:
    """One ask whose question and lines are each wider than the block."""
    return {
        "issue": _BIG + number,
        "asks": f"Switch to generation {_BIG} from {_LONG}, or leave it as it stands?",
        "lines": [
            "Nothing switches by itself, and nothing is removed while an attempt still runs.",
            f"dev-org answer {_BIG + number} {_LONG}",
        ],
    }


def _head(text: str) -> list[str]:
    """The printed lines down to the first blank one."""
    return text.split("\n\n", 1)[0].splitlines()


def _asks(text: str) -> list[str]:
    """The lines of the last block, from its ``NEEDS YOU`` heading on."""
    return text[text.index("NEEDS YOU") :].splitlines()


def _wide(lines: list[str]) -> list[str]:
    """The lines wider than the head may be."""
    return [line for line in lines if len(line) > _HEAD_WIDTH]


def test_the_record_head_fits_40_columns() -> None:
    for verdict in record.VERDICTS:
        head = _head(record.render(_long_twin(verdict)))
        assert len(head) > 3, f"the {verdict} head printed too few lines: {head}"
        assert _wide(head) == [], f"{verdict} head lines wider than {_HEAD_WIDTH}: {_wide(head)}"
    written = next(line for line in _head(record.render(_long_twin("refused"))) if line.startswith("by "))
    assert written.endswith("…")


def test_the_record_asks_fit_40_columns() -> None:
    asks = _asks(record.render(_long_twin("qualified")))
    assert asks[0] == "NEEDS YOU 12"
    assert sum(line.startswith("? ") for line in asks) == 12
    assert _wide(asks) == [], f"NEEDS YOU lines wider than {_HEAD_WIDTH}: {_wide(asks)}"
    words = " ".join(line[2:] for line in asks[1:4])
    assert words.startswith(f"#{_BIG} Switch to generation {_BIG} from")
