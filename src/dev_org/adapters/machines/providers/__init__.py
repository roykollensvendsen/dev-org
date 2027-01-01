"""Providers: external execution and decentralized work (issue #63, A66-A69).

Provider-neutral contracts (ExecutionProfile, ExecutionBackend,
WorkerPoolProvider, DecentralizedWorkProvider) plus in-memory simulators
make section 7.2's acceptance tests deterministic. Concrete providers sit
behind these contracts only when a need is documented. Attestation
verifies a rented machine is a genuine TEE of the profile's family
(AMD SEV-SNP, Intel TDX, or NVIDIA confidential compute) before anything
is sent to it.
"""

from dev_org.adapters.machines.providers.attestation import (
    ARK_FINGERPRINTS,
    FAMILIES,
    AttestationError,
    VerificationLevel,
    ask_report_script,
    parse_amd,
    parse_tdx,
    verify,
    verify_gpu,
    verify_quote,
)
from dev_org.adapters.machines.providers.contracts import (
    DEFAULT_CAPABILITIES,
    CapabilityReport,
    DecentralizedWorkProvider,
    ExecutionBackend,
    ExecutionProfile,
    WorkerPoolProvider,
    WorkerPoolSpec,
)
from dev_org.adapters.machines.providers.decentralized import (
    HippiusDecentralizedWorkProvider,
    TargonDecentralizedWorkProvider,
    WorkDispatcher,
    verify_result,
)
from dev_org.adapters.machines.providers.execution import (
    DirectExecutionBackend,
    IacExecutionBackend,
    KubernetesExecutionBackend,
)
from dev_org.adapters.machines.providers.trajrl import (
    PINNED_SHA256,
    PINNED_VERSION,
    PinnedProgram,
    ProgramRefused,
    admit,
    verify_pinned,
)
from dev_org.adapters.machines.providers.worker_pool import (
    CloudWorkerPoolProvider,
    Organization,
    OrganizationFactory,
    Vm,
)

__all__ = [
    "ARK_FINGERPRINTS",
    "DEFAULT_CAPABILITIES",
    "FAMILIES",
    "PINNED_SHA256",
    "PINNED_VERSION",
    "AttestationError",
    "CapabilityReport",
    "CloudWorkerPoolProvider",
    "DecentralizedWorkProvider",
    "DirectExecutionBackend",
    "ExecutionBackend",
    "ExecutionProfile",
    "HippiusDecentralizedWorkProvider",
    "IacExecutionBackend",
    "KubernetesExecutionBackend",
    "Organization",
    "OrganizationFactory",
    "PinnedProgram",
    "ProgramRefused",
    "TargonDecentralizedWorkProvider",
    "VerificationLevel",
    "Vm",
    "WorkDispatcher",
    "WorkerPoolProvider",
    "WorkerPoolSpec",
    "admit",
    "ask_report_script",
    "parse_amd",
    "parse_tdx",
    "verify",
    "verify_gpu",
    "verify_pinned",
    "verify_quote",
    "verify_result",
]
