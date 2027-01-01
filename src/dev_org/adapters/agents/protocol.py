"""The old address of the engine and language contracts, kept for their readers.

The core now defines both contracts in ``dev_org.model.contracts.adapter_contracts``
(ADR-DEV-043). This module only re-exports them, so the adapters and their
tests keep working until each has moved to the new address.
"""

from __future__ import annotations

from dev_org.model.contracts.adapter_contracts.engine import (
    ATTEMPT_ENV,
    OWNER_ENV,
    REPORT_PATH,
    AgentAdapter,
    Capabilities,
    DeliveryPartialError,
    EngineError,
    ModelUnknownError,
    SessionUsage,
    attempt_mark,
)
from dev_org.model.contracts.adapter_contracts.language import (
    ClassFacts,
    FileFacts,
    FunctionFacts,
    LanguageAdapter,
    Unit,
)

__all__ = [
    "ATTEMPT_ENV",
    "OWNER_ENV",
    "REPORT_PATH",
    "AgentAdapter",
    "Capabilities",
    "ClassFacts",
    "DeliveryPartialError",
    "EngineError",
    "FileFacts",
    "FunctionFacts",
    "LanguageAdapter",
    "ModelUnknownError",
    "SessionUsage",
    "Unit",
    "attempt_mark",
]
