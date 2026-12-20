"""Quality: measure the code, keep its history, and groom cleanups from it.

The code that measures quality owns this folder (ADR-DEV-036, issue #2020):
the measure itself and its document (:mod:`.measure`), the layers, limits
and grade cuts it reads (:mod:`.profile`), how steady each module is
(:mod:`.stability`), the jobs a module does (:mod:`.jobs`), the kept history
of past measures (:mod:`.history`), the deliveries counted per module
(:mod:`.deliveries`), and the cleanup issues filed from the worst finding
(:mod:`.groom`). Callers import the part they need from its own file.
"""
