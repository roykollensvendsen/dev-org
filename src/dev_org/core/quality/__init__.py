"""Quality: measure the code, keep its history, and turn it into cleanup work (ADR-DEV-036).

The folder holds the measure (:mod:`.measure`), the profile of layers, limits
and grade cuts (:mod:`.profile`), the kept history (:mod:`.history`), the job
list per module (:mod:`.jobs`), the cleanup groomer (:mod:`.groom`), the
recent deliveries per module (:mod:`.deliveries`) and the stability measure
(:mod:`.stability`). Callers import the part they need from its own file;
this package re-exports nothing, so importing one part never loads the rest.
"""
