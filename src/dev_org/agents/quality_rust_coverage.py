"""The old address of the Rust coverage reader (issue #3799).

It lives in :mod:`dev_org.agents.quality.rust_coverage` now.
"""

from __future__ import annotations

from dev_org.agents.quality.rust_coverage import REPORT_FILE, file_summary, files_map, read

__all__ = ["REPORT_FILE", "file_summary", "files_map", "read"]
