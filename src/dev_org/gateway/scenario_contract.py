"""The old address of the scenario contract, kept for its readers (issue #3325).

The core now defines ``CaseObservation``, ``CaseWatch`` and ``PENDING`` in
``dev_org.core.adapter_contracts.scenario`` (ADR-DEV-043). This module only
re-exports them, so a reader that has not moved keeps working; it is removed
once the last one has.
"""

from __future__ import annotations

from dev_org.core.adapter_contracts.scenario import PENDING, CaseObservation, CaseWatch

__all__ = ["PENDING", "CaseObservation", "CaseWatch"]
