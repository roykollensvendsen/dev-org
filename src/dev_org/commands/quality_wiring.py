"""The old address of the quality command's language choice, kept until its last reader has moved.

The choice lives in :mod:`dev_org.quality_reading` (issue #3600); this file
only hands its names on and adds nothing.
"""

from __future__ import annotations

from dev_org.quality_reading import (
    adapter_for,
    is_rust,
    is_rust_adapter,
    job_sentence,
    job_units,
    rust_coverage,
    rust_source,
)

__all__ = [
    "adapter_for",
    "is_rust",
    "is_rust_adapter",
    "job_sentence",
    "job_units",
    "rust_coverage",
    "rust_source",
]
