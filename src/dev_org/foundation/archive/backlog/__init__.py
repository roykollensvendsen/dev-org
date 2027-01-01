"""dev-org's own records of the backlog, read without a tracker (epic #4283).

:mod:`dev_org.foundation.archive.backlog.lookup` finds one old issue or pull request in the
newest backlog backup by its number (issue #4372). :mod:`dev_org.foundation.archive.backlog.fill`
turns the open issues the loop read into whole stored tasks, filling the
store from the tracker at each look (issue #4439). :mod:`dev_org.foundation.archive.backlog.export`
writes the whole stored backlog graph as one versioned document and imports
it back into an empty store, so the backlog survives a lost tracker or machine.
:mod:`dev_org.foundation.archive.backlog.closed_copy` keeps a copy of each issue dev-org closes
and looks it up by number without GitHub (issue #5003).
:mod:`dev_org.foundation.archive.backlog.closed_pulls` keeps a copy of each pull request that
merged or closed (issue #5029), and finds the one that closes an issue
for ``dev-org show`` when GitHub cannot be read (issue #5043).
"""
