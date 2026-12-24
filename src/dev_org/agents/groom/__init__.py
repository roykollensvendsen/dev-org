"""The backlog groomer and refill: what an engine proposes for the board (issue #3858).

``proposer`` asks an engine how to split or groom an issue that cannot be
picked, and writes the answer as a comment; ``rules`` is the grooming section
of the backlog skill it is given. ``refill`` drafts the next slices of the
open epics and files the ones the core chooses. The old top-level addresses
``groom_proposer``, ``groom_rules`` and ``refill_source`` stand for these.
"""
