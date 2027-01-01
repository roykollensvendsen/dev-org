"""Which schema changes only add, and which remove or rewrite (issue #4662).

The supervisor reviews a migration that adds tables, columns, indexes or
triggers; the owner still reads one that drops, deletes, truncates,
renames, updates rows or changes a column's type. A file under ``tests/`` only adds, whatever it says.
"""

from __future__ import annotations

import pytest

from dev_org.model.results.schema_change import is_migration, only_adds

MIGRATIONS = "src/dev_org/foundation/state/pg/pg_migrations.py"
BEFORE = 'STEPS = [\n    "CREATE TABLE a (id INT)",\n]\n'


def _with(statement: str) -> str:
    """The migrations file with one more statement added."""
    return BEFORE.replace("]\n", f'    "{statement}",\n]\n')


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE b (id INT)",
        "ALTER TABLE a ADD COLUMN name TEXT",
        "CREATE INDEX a_id ON a (id)",
        "CREATE TRIGGER a_seen AFTER INSERT ON a EXECUTE FUNCTION seen()",
    ],
)
def test_a_statement_that_adds_only_adds(statement: str) -> None:
    """New tables, columns, indexes and triggers are the supervisor's to review."""
    assert only_adds(MIGRATIONS, BEFORE, _with(statement))


@pytest.mark.parametrize(
    "statement",
    [
        "DROP TABLE a",
        "ALTER TABLE a DROP COLUMN id",
        "DELETE FROM a WHERE id = 1",
        "TRUNCATE a",
        "ALTER TABLE a RENAME TO b",
        "alter table a rename column id to key",
    ],
)
def test_a_statement_that_removes_or_rewrites_does_not_only_add(statement: str) -> None:
    """Every word that removes or renames keeps the owner's review, in any case of letters."""
    assert not only_adds(MIGRATIONS, BEFORE, _with(statement))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE devorg_backlog_tasks SET data = '{}'",
        "ALTER TABLE a ALTER COLUMN x TYPE text",
        "ALTER TABLE a ALTER COLUMN x SET DATA TYPE text",
    ],
)
def test_a_statement_that_rewrites_data_keeps_the_owner(statement: str) -> None:
    """Rewriting rows or a column's type is the owner's to review (OD-BOARD-14)."""
    assert not only_adds(MIGRATIONS, BEFORE, _with(statement))


def test_a_drop_that_was_already_there_does_not_count() -> None:
    """Only the lines the change adds are read, so an old drop is not held against it."""
    before = _with("DROP TABLE old")
    assert only_adds(MIGRATIONS, before, before.replace("]\n", '    "CREATE TABLE c (id INT)",\n]\n'))


def test_a_test_may_drop_the_tables_it_made() -> None:
    """A migration file under tests/ only adds, whatever it says."""
    assert only_adds("tests/test_pg_migrations.py", BEFORE, _with("DROP TABLE a"))


def test_a_migration_is_known_by_its_path() -> None:
    """The risk rules read a path holding the word migration as a schema migration."""
    assert is_migration(MIGRATIONS)


def test_any_other_path_is_not_a_migration() -> None:
    """A path without the word is not read as a schema change."""
    assert not is_migration("src/dev_org/core/merge/steps/merge/review_ask.py")
