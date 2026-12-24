"""The status commands take only the record contracts they use (issue #3910, epic #2917).

``Store`` is the contract for every kind of stored record. The status, health
and show commands each read a few kinds, so each names a small contract of its
own. These tests hold each of the three to that, as the quality measure sees it.
"""

from __future__ import annotations

import pathlib

from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands.status import gather, health_gather, show_gather
from dev_org.core.quality import history
from dev_org.state.store import Store

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


def test_the_quality_measure_lists_no_file_of_the_status_commands() -> None:
    adapter = PythonAdapter()
    folder = SRC / "commands" / "status"
    facts = [adapter.read(SRC, path) for path in adapter.files(SRC) if folder in path.parents]
    assert len(facts) >= 3
    assert history.whole_store(facts) == []


def test_each_status_command_asks_for_a_contract_without_the_whole_store() -> None:
    contracts = (gather.StatusRecords, health_gather.HealthRecords, show_gather.ShownRecords)
    for contract in contracts:
        assert Store not in contract.__mro__, contract.__name__
