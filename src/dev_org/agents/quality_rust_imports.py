"""The old address of the Rust import reader (issue #3799).

It lives in :mod:`dev_org.agents.quality.rust_imports` now.
"""

from __future__ import annotations

from dev_org.agents.quality.rust_imports import RustImports, module_path, rust_imports

__all__ = ["RustImports", "module_path", "rust_imports"]
