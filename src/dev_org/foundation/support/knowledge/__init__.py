"""Knowledge module: experience memory for roles and organizations.

Section 8.6: learning from tasks is preserved as small, versioned, searchable
experience records, not as unbounded copying of conversation history. The
module exposes engine-independent `propose`, `retrieve`, `feedback`, `review`,
and `deprecate` operations. This task (issue t-GH-100) delivers role and
project knowledge with the right scope enforced: shared role knowledge and
project-specific knowledge are both fetched for a relevant issue, and a
request for the wrong project scope is refused (acceptance test A56).
"""

from dev_org.foundation.support.knowledge.memory import (
    ConflictingAdvice,
    KnowledgeMemory,
    KnowledgeProposal,
    KnowledgeRetrieval,
    ScopeRefusedError,
)

__all__ = [
    "ConflictingAdvice",
    "KnowledgeMemory",
    "KnowledgeProposal",
    "KnowledgeRetrieval",
    "ScopeRefusedError",
]
