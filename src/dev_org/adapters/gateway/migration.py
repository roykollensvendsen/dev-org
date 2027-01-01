"""Board migration: move issues between boards with mapping and priority.

Implements issues #59 (A09) and #102 (A72). A project can move between
boards and back with conflicts and unmapped fields surfaced before any write
(section 4):

- export from one board in the versioned format,
- preview an import: what would be created, changed, and omitted, which
  fields have no target mapping (they are reported, never silently dropped),
  and which existing issues the import would overwrite (a conflict),
- import only with an explicit choice, preserving internal IDs and priority.

The migration is explicit export and previewable import, not continuous
two-way synchronization: nothing is overwritten without an explicit choice,
and the import report states what was created, changed, omitted, and lost
or adapted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypedDict, cast

from dev_org.foundation.archive.backlog import export as backlog_export
from dev_org.foundation.state.models import BacklogTask

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

    from dev_org.foundation.state.store import BacklogStore
    from dev_org.model.contracts.adapter_contracts.board import BoardAdapter


#: The versioned export format for board migration (section 4).
WORK_V1 = "dev-org.work.v1"

#: The versioned export format for dev-org's own backlog (docs/design/own-backlog.md).
#: It adds to ``dev-org.work.v1`` what that lacks: the task's own ID, its text,
#: its dependencies, its author, and one number per tracker. The backlog module
#: owns it and reads it back into an empty store (issue #4661).
WORK_V2 = backlog_export.SCHEMA

#: Source export fields that map onto a target board's owned fields, with the
#: target-side name each one is written as. Source fields absent from this map
#: (and not identity metadata) have no local mapping and are reported as lost.
MAPTABLE: dict[str, str] = {
    "title": "title",
    "status": "state",
    "priority": "priority",
    "labels": "labels",
    "body": "body",
}

#: Export fields that identify an issue or link it to its origin; these are
#: preserved as references, never written as target board content.
IDENTITY_FIELDS = frozenset({"external_id", "internal_id"})

#: Owned fields every board exposes a current value for; divergence here is a
#: conflict (the target changed after the export).
_COMPARABLE_FIELDS = ("title", "state", "body")


class ExportedIssue(TypedDict, total=False):
    """One issue in the dev-org.work.v1 export format."""

    external_id: str
    internal_id: str | None
    title: str
    status: str
    priority: str
    labels: list[str]
    body: str


class WorkExport(TypedDict, total=False):
    """The dev-org.work.v1 export format (section 4)."""

    schema: str
    project_id: str
    exported_at: str
    issues: list[ExportedIssue]


class ExportedTask(TypedDict, total=False):
    """One task in the dev-org.work.v2 export format.

    Every field is read from the stored backlog task through the store's
    narrow task contract (:meth:`BacklogStore.all_backlog_tasks`), so the
    export holds every task the store does, closed ones too.
    """

    id: str
    title: str
    text: str
    priority: str
    status: str
    labels: list[str]
    dependencies: list[str]
    author: str
    tracker_numbers: dict[str, int]


class ExportedChange(TypedDict):
    """One kept change to a task in the dev-org.work.v2 export format."""

    task_id: str
    changed_at: str
    changed_by: str
    changed: dict[str, object]


class WorkExportV2(TypedDict, total=False):
    """The dev-org.work.v2 export format (docs/design/own-backlog.md).

    A file written before the export carried history has no ``changes``.
    """

    schema: str
    exported_at: str
    tasks: list[ExportedTask]
    changes: list[ExportedChange]


@dataclass
class MigrationReport:
    """What an import did or would do: created, changed, conflicts, lost fields."""

    created: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    omitted: list[str] = field(default_factory=list)
    #: Issues already present whose current content differs from the import:
    #: importing would overwrite a concurrent change (section 4).
    conflicts: list[str] = field(default_factory=list)
    #: Fields with no mapping on the target, per issue, so none is dropped silently.
    lost_fields: dict[str, list[str]] = field(default_factory=dict)

    def summary(self) -> dict[str, object]:
        """The report as a plain dict."""
        return {
            "created": self.created,
            "changed": self.changed,
            "omitted": self.omitted,
            "conflicts": self.conflicts,
            "lost_fields": self.lost_fields,
        }


def export_work_v2(store: BacklogStore) -> WorkExportV2:
    """Shape every stored backlog task into the dev-org.work.v2 format.

    Reads the tasks through the store's narrow task contract
    (:meth:`BacklogStore.all_backlog_tasks`), so every task the store holds is
    exported, closed ones too. The export carries what a task itself says: its
    own ID, title, text, priority, status, labels, dependencies, author and
    one number per tracker. It also carries every kept change to a task, in
    stored order (:meth:`BacklogStore.backlog_changes`). It never reads the
    settings, so a key, token or password cannot leak into the file. The
    document is the backlog module's own export, which
    :func:`dev_org.foundation.archive.backlog.export.import_backlog` reads back into an empty
    store (issue #4661), as :func:`read_work_v2` and :func:`import_work_v2` do
    here (issue #4328). Neither reads the changes back yet.
    """
    return cast("WorkExportV2", backlog_export.export(store))


def write_work_v2(store: BacklogStore, path: Path, *, at: datetime | None = None) -> Path:
    """Write every stored task to ``path`` as a dev-org.work.v2 file.

    The file is the export of :func:`export_work_v2`, as sorted, indented
    JSON, so two exports of the same tasks differ only in their time;
    ``at``, when given, is the export time written, so they need not.
    Returns the path written.
    """
    if at is None:
        return backlog_export.write_export(store, path)
    exported = export_work_v2(store)
    exported["exported_at"] = at.isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(exported, indent=2, sort_keys=True, ensure_ascii=True)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def read_work_v1(path: Path) -> WorkExport:
    """Read a dev-org.work.v1 file back, refusing any other format."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != WORK_V1:
        msg = f"{path} is not a {WORK_V1} file"
        raise ValueError(msg)
    return cast("WorkExport", data)


class ImportRefusedError(ValueError):
    """A dev-org.work.v2 file or store an import refuses before writing anything."""


def read_work_v2(path: Path) -> list[BacklogTask]:
    """Read a dev-org.work.v2 file into whole tasks, refusing a file that cannot be imported.

    A file in another format, or with a dependency on a task it does not
    hold, is refused with :class:`ImportRefusedError` naming the format or
    the task. Nothing is written, so a refused file leaves every store as it was.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    schema = data.get("schema") if isinstance(data, dict) else None
    if schema != WORK_V2:
        msg = f"{path} is in the format {schema!r}, not {WORK_V2}"
        raise ImportRefusedError(msg)
    tasks = [BacklogTask.model_validate(row) for row in data.get("tasks", [])]
    _check_dependencies(tasks)
    return tasks


def _check_dependencies(tasks: list[BacklogTask]) -> None:
    """Refuse tasks whose dependencies name a task the same file does not hold."""
    held = {task.id for task in tasks}
    for task in tasks:
        missing = sorted(set(task.dependencies) - held)
        if missing:
            msg = f"task {task.id} depends on {', '.join(missing)}, which the file does not hold"
            raise ImportRefusedError(msg)


def import_work_v2(store: BacklogStore, tasks: list[BacklogTask], *, by: str, at: datetime) -> int:
    """Save every task into an empty store, through its narrow task contract.

    A store that already holds tasks is refused with :class:`ImportRefusedError`
    naming how many, and nothing is written. Returns the number of tasks saved.
    """
    held = len(store.all_backlog_tasks())
    if held:
        msg = f"the store already holds {held} tasks; an import needs an empty store"
        raise ImportRefusedError(msg)
    for task in tasks:
        store.save_backlog_task(task, by=by, at=at)
    return len(tasks)


class BoardMigration:
    """Export from one board and preview-import into another (section 4)."""

    def __init__(self, *, source: BoardAdapter, target: BoardAdapter) -> None:
        """Bind the migration to the source and target board adapters."""
        self.source = source
        self.target = target

    def preview(self, exported: WorkExport) -> MigrationReport:
        """Preview an import without writing: what would happen.

        The preview names the issues that would be created, which existing
        issues a write would overwrite (conflicts), which fields have no
        mapping on the target (lost_fields), and which issues are omitted.
        Nothing is written (section 4: import must first be previewable).
        """
        self._check_schema(exported.get("schema"))
        report = MigrationReport()
        for issue in exported.get("issues", []):
            plain: dict[str, object] = dict(issue.items())
            external_id = str(plain["external_id"])
            report.lost_fields[external_id] = self._lost_fields(plain)
            if not self._target_has(external_id):
                report.created.append(external_id)
                continue
            report.changed.append(external_id)
            if self._conflicts(plain, external_id):
                report.conflicts.append(external_id)
        return report

    def import_(self, exported: WorkExport, *, confirm: bool) -> MigrationReport:
        """Import the export into the target board, only with explicit choice.

        Refuses unless ``confirm`` is true: nothing is overwritten without
        an explicit choice (section 4). Preserves mapping and priority from
        the export, and never creates a second active issue or orders a
        build by itself (A09: one active issue, zero extra builds). Fields
        with no target mapping are reported, never silently dropped (A72).
        """
        if not confirm:
            msg = "import refused: pass confirm=True to overwrite the target"
            raise ValueError(msg)
        self._check_schema(exported.get("schema"))
        report = self.preview(exported)
        for issue in exported.get("issues", []):
            external_id = str(issue["external_id"])
            fields: dict[str, object] = {
                "title": issue.get("title", ""),
                "state": issue.get("status", ""),
                "priority": issue.get("priority", "P2"),
                "body": issue.get("body", ""),
            }
            if issue.get("labels"):
                fields["labels"] = issue["labels"]
            self.target.update_issue(external_id, fields)
        return report

    # -- helpers ------------------------------------------------------------

    def _check_schema(self, schema: object) -> None:
        """Refuse an export format this migration does not understand."""
        if schema != WORK_V1:
            msg = f"unsupported export schema {schema}"
            raise ValueError(msg)

    def _lost_fields(self, issue: dict[str, object]) -> list[str]:
        """Fields the export carries but the target has no mapping for.

        Identity and reference fields are preserved, not lost; every other
        present field that is not in the mapping is reported so it is never
        dropped silently (A72).
        """
        present = {name for name, value in issue.items() if value not in (None, "", [])}
        unmapped = present - IDENTITY_FIELDS - set(MAPTABLE)
        return sorted(unmapped)

    def _conflicts(self, issue: dict[str, object], external_id: str) -> bool:
        """Whether the issue already on the target differs from the import.

        A field that both the export and the target hold, and whose values
        disagree, means the target changed after the export: importing would
        overwrite a concurrent change, so it is surfaced as a conflict.
        """
        for name in _COMPARABLE_FIELDS:
            incoming = issue.get(name)
            if incoming in (None, ""):
                continue
            existing = self.target.read_issue(external_id).get(name)
            if str(existing) != str(incoming):
                return True
        return False

    def _target_has(self, external_id: str) -> bool:
        """Whether the target board already holds the issue (by external id)."""
        try:
            self.target.read_issue(external_id)
        except KeyError, IndexError, ValueError:
            return False
        else:
            return True


__all__ = [
    "WORK_V1",
    "WORK_V2",
    "BoardMigration",
    "ExportedChange",
    "ExportedIssue",
    "ExportedTask",
    "ImportRefusedError",
    "MigrationReport",
    "WorkExport",
    "WorkExportV2",
    "export_work_v2",
    "import_work_v2",
    "read_work_v1",
    "read_work_v2",
    "write_work_v2",
]
