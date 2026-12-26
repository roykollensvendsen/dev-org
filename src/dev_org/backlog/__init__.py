"""dev-org's own records of the backlog, read without a tracker (epic #4283).

:mod:`dev_org.backlog.lookup` finds one old issue or pull request in the
newest backlog backup by its number (issue #4372).
:mod:`dev_org.backlog.backup_write` writes one dated backup file a day, in
the shape ``lookup`` reads (epic #4283). :mod:`dev_org.backlog.fill` turns
the open issues the loop read into whole stored tasks, filling the store from
the tracker at each look (issue #4439). Nothing here calls a tracker.
"""
