"""The old path of ``JobRequest``; it only passes on the core's record.

What one job in a rented room is asked to do is part of the core's machines
door (issue #3502), so the commands describe a job without importing this layer.
"""

from __future__ import annotations

from dev_org.model.machines.machines_door import JobRequest

__all__ = ["JobRequest"]
