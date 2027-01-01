"""Board export/import portability, checked against A72.

Issue #102's criteria say a project must move between boards and back with
conflicts and unmapped fields surfaced (A72):

1. export a project with issues from the local adapter and import it into an
   empty GitHub test install: internal IDs and supported fields survive, and
   external IDs are linked without duplicates;
2. export from GitHub and preview import back to the local adapter: a board
   whose content already differs is surfaced as a conflict before writing;
3. a field the local board has no mapping for (GitHub ``milestone``) is
   reported in the preview, never silently dropped.

The GitHub side is exercised through a deterministic in-memory install plus
the pure export shaper, so the whole path runs without a live API.
"""

from __future__ import annotations

import importlib
import itertools
import pathlib
import tempfile

from dev_org.adapters.gateway.github import GitHubAdapter, export_work_v1
from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.adapters.gateway.migration import BoardMigration
from dev_org.adapters.gateway.redmine import RedmineAdapter
from dev_org.model.contracts.adapter_contracts import board as core_board

#: One folder for every scratch board of this file, removed when the run ends (issue #4644).
_BOARDS = tempfile.TemporaryDirectory(prefix="dev-org-a72-")
_NUMBERS = itertools.count()


def test_every_board_adapter_fulfils_the_core_board_contract(tmp_path):
    """The GitHub, Redmine and local boards all fit the board contract the core defines (issue #3454)."""
    local = LocalBoardAdapter(board=LocalBoard(tmp_path))
    assert isinstance(local, core_board.BoardAdapter)
    assert isinstance(RedmineAdapter(), core_board.BoardAdapter)
    assert issubclass(GitHubAdapter, core_board.BoardAdapter)


def test_the_old_board_contract_path_re_exports_the_core_one():
    """The gateway's old address gives the very same contract objects, for one release."""
    # Loaded by name, so this file holds no import of the old address (issue #3786).
    old_protocol = importlib.import_module("dev_org.adapters.gateway.protocol")
    assert old_protocol.BoardAdapter is core_board.BoardAdapter
    assert old_protocol.MilestoneBoard is core_board.MilestoneBoard
    assert {"BoardAdapter", "MilestoneBoard"} <= set(old_protocol.__all__)


class InMemoryGithub:
    """A deterministic empty GitHub test install behind the board contract."""

    def __init__(self) -> None:
        """Create an empty install."""
        self.issues: dict[str, dict[str, object]] = {}

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return every stored issue in the common work model."""
        return [dict(self.issues[key], external_id=key) for key in sorted(self.issues)]

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one stored issue."""
        try:
            return dict(self.issues[external_id])
        except KeyError:
            msg = f"no issue {external_id}"
            raise KeyError(msg) from None

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Merge owned fields into the stored issue, creating if absent."""
        merged = {**self.issues.get(external_id, {}), **fields, "external_id": external_id}
        self.issues[external_id] = merged


def make_local(
    *, with_issue: bool = True, issue_id: str = "t-102", title: str = "Port issues between boards"
) -> LocalBoardAdapter:
    """A local adapter on a scratch board, optionally holding one issue."""
    board = LocalBoard(str(pathlib.Path(_BOARDS.name) / f"board-{next(_NUMBERS)}"))
    if with_issue:
        board.save_issue(
            issue_id,
            {
                "external_id": issue_id,
                "internal_id": issue_id,
                "title": title,
                "state": "In progress",
                "priority": "P0",
                "labels": ["area:gateway"],
            },
        )
    return LocalBoardAdapter(board=board)


def test_a_project_moves_from_the_local_adapter_to_an_empty_github_install():
    local = make_local()
    github = InMemoryGithub()
    migration = BoardMigration(source=local, target=github)

    exported = local.export_work_v1()
    report = migration.import_(exported, confirm=True)

    # Internal IDs are preserved in the export and supported fields survive
    # the move; one active issue on the target, no duplicate (A09, A72).
    assert exported["issues"][0]["internal_id"] == "t-102"
    assert report.summary()["created"] == ["t-102"]
    assert github.issues["t-102"]["priority"] == "P0"
    assert github.issues["t-102"]["title"] == "Port issues between boards"
    assert len(github.fetch_changes()) == 1


def test_an_export_from_github_previews_a_conflict_back_into_the_local_board():
    gh_raw = [
        {
            "number": 102,
            "title": "Port issues between boards",
            "state": "open",
            "body": "Let boards move",
            "labels": [],
        }
    ]
    exported = export_work_v1(gh_raw)
    # The local board already holds the same issue, and disagrees about the
    # title: importing would overwrite a concurrent change, so it surfaces.
    local = make_local(with_issue=True, issue_id="102", title="A newer local title")
    github = InMemoryGithub()
    migration = BoardMigration(source=github, target=local)

    preview = migration.preview(exported)

    assert "102" in preview.conflicts
    # An existing issue is not created twice (external ID linked, no duplicate).
    assert preview.summary()["created"] == []
    assert "102" in preview.summary()["changed"]


def test_a_github_only_field_is_reported_lost_not_dropped_on_a_local_import():
    gh_raw = [
        {
            "number": 103,
            "title": "A fresh GitHub issue",
            "state": "open",
            "body": "",
            "labels": [],
            "milestone": {"title": "v1.0"},
        }
    ]
    exported = export_work_v1(gh_raw)
    empty = make_local(with_issue=False)
    github = InMemoryGithub()
    migration = BoardMigration(source=github, target=empty)

    preview = migration.preview(exported)

    # The milestone has no counterpart on the local board; it is named, so it
    # is never dropped in silence (A72).
    assert preview.lost_fields["103"] == ["milestone"]
    # Writing still delivers the fields the local board does understand.
    report = migration.import_(exported, confirm=True)
    assert report.summary()["created"] == ["103"]
    assert empty.read_issue("103")["title"] == "A fresh GitHub issue"
