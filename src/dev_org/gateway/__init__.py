"""Gateway module: the only path for external side effects."""

from dev_org.core.adapter_contracts.board import BoardAdapter
from dev_org.core.adapter_contracts.gateway import Gateway, GitPrAdapter, MergeAdapter
from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.gateway.migration import WORK_V1, BoardMigration, MigrationReport
from dev_org.gateway.outside_agents.a2a import A2A_PROTOCOL, A2AAdapter, AgentCard
from dev_org.gateway.redmine import InMemoryRedmine, RedmineAdapter
from dev_org.gateway.service import ExternalOperation, GatewayService, OperationJournal

__all__ = [
    "A2A_PROTOCOL",
    "WORK_V1",
    "A2AAdapter",
    "AgentCard",
    "BoardAdapter",
    "BoardMigration",
    "ExternalOperation",
    "Gateway",
    "GatewayService",
    "GitHubAdapter",
    "GitPrAdapter",
    "InMemoryRedmine",
    "LocalBoard",
    "LocalBoardAdapter",
    "MergeAdapter",
    "MigrationReport",
    "OperationJournal",
    "RedmineAdapter",
]
