"""The backlog groomer: an engine prepares unready issues and drafts new slices (issue #3858).

``proposer.py`` asks an engine how to split or complete an issue, ``rules.py``
gives it the grooming rules of the backlog skill, and ``refill.py`` drafts the
next slices of the open epics when the ready stock is short.
"""
