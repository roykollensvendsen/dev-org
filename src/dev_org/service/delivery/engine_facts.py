"""The one door the lane, place and work commands ask about engines (issue #3386).

A command may not import an engine adapter's files (epic #3322). This door
offers only what those commands use: the lane counts, the daily spend limit,
today's spend with the day and trace events it is counted from, and the
lookup of one engine, and each engine's lane limits (issue #4472). The work
command also takes its configured engine, the ledger of engine attempts with
its daily cap, the diagnosis engine and the groomer's proposer from here
(issue #3571), and the session that may only read the code (issue #4501).
The attempt runner takes the engine setting, the engine names, the build
request with its default OpenCode adapter, and the engine's key environment
from here, since the service no longer hands them in (issue #3732). The
agents and the trace reader in engine_spend own every answer; nothing is
worked out here.
"""

from __future__ import annotations

from dev_org.adapters.agents.diagnosis_engine import ClaudeCodeDiagnosis
from dev_org.adapters.agents.engine_settings import (
    claude_code_attempts_per_day,
    configured_engine,
    engine_attempts_ledger,
    engine_env,
    engine_setting,
    lane_counts,
    lane_limits,
    opencode_usd_per_day,
    place_lane_counts,
    record_engine_attempt,
)
from dev_org.adapters.agents.groom.proposer import GroomProposer, claude_print
from dev_org.adapters.agents.reading_session import ClaudeCodeReader
from dev_org.adapters.agents.registry import EngineBuild, lookup, names, opencode_adapter
from dev_org.service.delivery.engine_spend import SpendTally, opencode_spend, oslo_day, read_events

__all__ = [
    "ClaudeCodeDiagnosis",
    "ClaudeCodeReader",
    "EngineBuild",
    "GroomProposer",
    "SpendTally",
    "claude_code_attempts_per_day",
    "claude_print",
    "configured_engine",
    "engine_attempts_ledger",
    "engine_env",
    "engine_setting",
    "lane_counts",
    "lane_limits",
    "lookup",
    "names",
    "opencode_adapter",
    "opencode_spend",
    "opencode_usd_per_day",
    "oslo_day",
    "place_lane_counts",
    "read_events",
    "record_engine_attempt",
]
