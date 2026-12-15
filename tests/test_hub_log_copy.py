"""A test project's hub: its own log store, and that log copied to a second place (t-GH-782).

The first proof of ADR-DEV-030 / DEL-R60: ``dev-org init --hub <project>``
turns a machine into a hub for one project, whose deliveries write to the
project's own log store. That log is copied to a second place as it is
written, and ``dev-org reconstruct`` rebuilds the log from the copy when the
primary is gone — so a hub on another machine delivers while the laptop is
off, and a machine that vanishes does not take the log with it.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev_org import cli_shell
from dev_org import service as dev_org_service
from dev_org.commands import init as init_command
from dev_org.commands import reconstruct as reconstruct_command
from dev_org.core.log import FileLogStore, make_record
from dev_org.state import forms, replica

#: The one project the tests set a hub up for.
_PROJECT = "owner/test-project"


def _picked_record() -> object:
    """One ``delivery.picked`` log record, the word a delivery writes when it takes an issue."""
    return make_record(
        "delivery.picked",
        _PROJECT,
        {"title": "prove the hub", "priority": 1, "reason": "clear and ready"},
        issue=42,
        occurred_at="2026-12-15T09:00:00Z",
    )


def _hub_args(project: str | None = _PROJECT) -> SimpleNamespace:
    """The parsed arguments ``dev-org init --hub`` hands its handler."""
    return SimpleNamespace(hub=project)


def _run_init(project: str) -> int:
    """Run ``dev-org init --hub <project>`` and return its exit code."""
    return init_command.init(_hub_args(project))


def test_init_hub_sets_up_one_projects_own_log_store() -> None:
    """``init --hub <project>`` writes a hub manifest and a log store for that project.

    Criterion 1 of t-GH-782: the command sets up a hub for one project with
    its own log store. The manifest names the one project and its log; the
    store accepts that project's delivery event; a second project is refused,
    because one hub serves one project (DEL-R9).
    """
    config = dev_org_service.CONFIG_DIR

    assert _run_init(_PROJECT) == 0

    manifest = replica.read_hub_manifest(config)
    assert manifest is not None
    assert manifest["project"] == _PROJECT

    # The hub's delivery lands in its own log store (criterion 2): the word a
    # delivery writes when it picks an issue reads back from that store.
    log_store = FileLogStore(manifest["log"])
    log_store.append(_picked_record())  # type: ignore[arg-type]
    assert any(r.event_type == "delivery.picked" for r in log_store.read_all())

    # The hub's one project has its own log place, distinct from the operator's.
    assert Path(manifest["log"]).is_dir()
    assert Path(manifest["replica"]).name == replica.REPLICA_FILENAME

    # A second project is refused, and the first manifest is intact.
    with pytest.raises(cli_shell.CliError):
        init_command.init(_hub_args("owner/other-project"))
    assert replica.read_hub_manifest(config)["project"] == _PROJECT


def test_the_hub_log_is_copied_to_a_second_place_as_written() -> None:
    """Every record the log store takes is mirrored to a second file as it is written.

    Criterion 3 (first half): a hub's log is copied to a second place as it
    is written. Each append lands in the primary log *and* in the second copy,
    under its own clearly named folder so the two copies are never confused.
    """
    state = forms.state_dir()
    primary = FileLogStore(str(state / "log"))
    primary.place.mkdir(parents=True, exist_ok=True)
    second = replica.replica_path(state)
    mirror = replica.LogReplica(primary, second)

    first = mirror.append(_picked_record())  # type: ignore[arg-type]
    second_record = mirror.append(_picked_record())  # type: ignore[arg-type]

    # Both the primary store and the second copy hold the same records.
    assert [r.seq for r in primary.read_all()] == [1, 2]
    copied = mirror.replica_records()
    assert [r.seq for r in copied] == [1, 2]
    lines = [ln for ln in second.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert lines == [first.to_json_line(), second_record.to_json_line()]


def test_a_failed_copy_never_undoes_the_primary_log(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the second copy cannot be written, the authoritative log keeps the record.

    The copy is best-effort (A28): a failure to write the second file must not
    fail the primary log's write, which is the authoritative history. The
    record is still in the primary store and reads back.
    """
    state = forms.state_dir()
    primary = FileLogStore(str(state / "log"))
    primary.place.mkdir(parents=True, exist_ok=True)

    def refuse_copy(*_args: object, **_kwargs: object) -> None:
        reason = "the second place is full"
        raise OSError(reason)

    monkeypatch.setattr(replica.LogReplica, "_copy", refuse_copy)
    mirror = replica.LogReplica(primary, replica.replica_path(state))

    stored = mirror.append(_picked_record())  # type: ignore[arg-type]

    assert [r.event_id for r in primary.read_all()] == [stored.event_id]
    assert mirror.replica_records() == []


def test_reconstruct_rebuilds_the_hub_log_from_its_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """``reconstruct`` brings a lost hub log back from the second copy.

    Criterion 3 (second half): reconstruct rebuilds the state from the copy.
    The primary log is emptied (the loss), the copy survives, and reconstruct
    re-appends from the copy. It is idempotent: a second run adds nothing.
    """
    config = dev_org_service.CONFIG_DIR
    assert _run_init(_PROJECT) == 0

    manifest = replica.read_hub_manifest(config)
    assert manifest is not None
    # The hub takes two delivery events, so both are in the primary and its copy.
    mirror = replica.LogReplica(FileLogStore(manifest["log"]), manifest["replica"])
    mirror.append(_picked_record())  # type: ignore[arg-type]
    mirror.append(_picked_record())  # type: ignore[arg-type]
    copied_ids = {r.event_id for r in mirror.replica_records()}
    assert len(copied_ids) == 2

    # The loss: the primary store file is gone; only the second copy is left.
    primary_path = Path(manifest["log"]) / "events.jsonl"
    assert primary_path.exists()
    primary_path.unlink()

    def _reconstruct() -> int:
        return reconstruct_command.reconstruct(SimpleNamespace())

    # Rebuilding needs no durable store: the machine that held the log is not
    # here, but the copy is.
    monkeypatch.setattr(dev_org_service, "CONFIG_DIR", config)
    monkeypatch.setattr(dev_org_service, "log_store", FileLogStore)
    assert _reconstruct() == int(cli_shell.Exit.OK)

    rebuilt = FileLogStore(manifest["log"]).read_all()
    assert {r.event_id for r in rebuilt} == copied_ids
    # The primary store is consistent again and reads oldest first.
    assert [r.seq for r in rebuilt] == [1, 2]

    # Idempotent: a second reconstruct adds nothing.
    assert _reconstruct() == int(cli_shell.Exit.OK)
    assert [r.seq for r in FileLogStore(manifest["log"]).read_all()] == [1, 2]


def test_a_broken_or_foreign_manifest_is_no_hub() -> None:
    """A manifest that is not ``dev-org.hub-manifest.v1`` reads as no hub.

    The reader is tolerant: only a well-formed hub manifest names a hub. A
    different file under the same name is treated as no hub, so reconstruct
    never guesses a log place from a broken or foreign document.
    """
    config = dev_org_service.CONFIG_DIR
    path = replica.hub_manifest_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": "something-else", "project": _PROJECT}), encoding="utf-8")

    assert replica.read_hub_manifest(config) is None
