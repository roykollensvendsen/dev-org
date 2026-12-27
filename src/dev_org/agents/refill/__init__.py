"""The backlog refill engine: an engine prepares unready issues and drafts new slices (issue #5169).

``groom_proposer.py`` asks an engine how to split or complete an issue,
``rules.py`` gives it the grooming rules of the backlog skill, and
``refill_source.py`` drafts the next slices of the open epics when the ready
stock is short.
"""
