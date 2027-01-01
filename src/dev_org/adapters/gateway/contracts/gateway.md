# Contract `gateway`, version 1

Provided by `dev_org.adapters.gateway` (MOD-R9). Form: a Python protocol.

What the core may ask of the board and the code host, never how GitHub or
Redmine answers. The core defines it (ADR-DEV-043, issues #3776 and #3785):
`Gateway`, `GitPrAdapter`, `PartialReleaseAdapter` and `MergeAdapter` live in
`dev_org.model.contracts.adapter_contracts.gateway`, and `BoardAdapter` in
`dev_org.model.contracts.adapter_contracts.board`. The gateway's own files read them
from there. `dev_org.adapters.gateway.protocol` only re-exports them for one release.
Naming the core's address here raised the minor version to 1.9; the names
and what they promise are unchanged.
The scenario run reads one issue through `CaseObservation` and `CaseWatch`
(issue #2159). Adding them raised the minor version to 1.1; nothing a consumer
relied on changed. The core now defines both in
`dev_org.model.contracts.adapter_contracts.scenario` (ADR-DEV-043, issue #3325), and the
gateway's scenario watch fulfils them from there. The new address raised the
minor version to 1.5; the names and what they promise are unchanged. The old
gateway address that re-exported them is gone, since no reader used it any
more (issue #3686). Removing it raised the minor version to 1.8; every
consumer already reads the core's address, so none relied on it.

The loop's board reads (issue #2338) use three more names: the file-based
board `dev_org.adapters.gateway.local.LocalBoard` with its adapter
`dev_org.adapters.gateway.local.LocalBoardAdapter`, and
`dev_org.adapters.gateway.dependency_reads.closed_dependency_states`, the state of each
dependency that is no open issue. The `gh` runner such a read takes is
`GhRunner`, which the core names in `dev_org.model.contracts.adapter_contracts.gateway`. Adding them raised the minor
version to 1.2; nothing a consumer relied on changed.

`CaseObservation` also carries `comments`, the issue's comment bodies, and
`attempts_ended`, how many attempts on it have ended (issue #2594). Both have
a default. Adding them raised the minor version to 1.3; nothing a consumer
relied on changed.

`MilestoneBoard` lists the issues of one
milestone, each as `number`, `state` and `state_reason`; the iteration report
reads its slices through it (issue #3550). The core defines it in
`dev_org.model.contracts.adapter_contracts.board` (ADR-DEV-043), and the gateway names
that same protocol, so a command can type its board without importing the
gateway. The GitHub adapter and
`LocalBoardAdapter` both answer it. Adding it raised the minor version to 1.4;
nothing a consumer relied on changed.

`BoardAdapter` is defined in `dev_org.model.contracts.adapter_contracts.board` too, beside
`MilestoneBoard` (ADR-DEV-043, issue #3454). `dev_org.adapters.gateway.protocol` only
re-exports it for one release, so a reader that has not moved keeps working.
The GitHub, Redmine and local boards fulfil it unchanged. The new address
raised the minor version to 1.6; the names and what they promise are unchanged.

`ConflictHandOff`, where the merge pass sends a pull request it cannot update,
is defined in `dev_org.model.contracts.adapter_contracts.conflict` (ADR-DEV-043, issue
#3691), so the core no longer imports the gateway layer at all.
`dev_org.adapters.gateway.protocol` re-exports it for one release. The new address
raised the minor version to 1.7; the name and what it promises are unchanged.

`MergeAdapter.arm_auto_merge` raises `RebaseRefusedError`, defined in
`dev_org.model.contracts.adapter_contracts.gateway`, when GitHub cannot rebase the branch
commit by commit (issue #4727). It is a `RuntimeError`, so a caller that caught
every refusal still catches it. Adding it raised the minor version to 1.10.
It raises `DraftRefusedError`, also a `RuntimeError` defined there, when
GitHub refuses because the pull request is a draft (issue #4868). Adding it
raised the minor version to 1.11.
It raises `ClosedRefusedError`, a `RuntimeError` defined there too, when
GitHub refuses because the pull request is closed (issue #5014), and asks for
the arm once more when GitHub answers "Head branch is out of date", as it does
for "Base branch was modified". Adding it raised the minor version to 1.12.
`MilestoneBoard` also gives each issue `criteria_count`, the acceptance
criteria its body holds, so the iteration report can give the partial share
for two and for three criteria (BOARD-R26, issue #5700). The fields it gave
before are unchanged. Adding it raised the minor version to 1.13.
`MergeAdapter.arm_auto_merge` raises `BehindMainRefusedError`, a
`RuntimeError` defined in `dev_org.model.contracts.adapter_contracts.gateway`,
when GitHub still answers "Base branch was modified" or "Head branch is out
of date" after the one extra ask: the branch stays behind main (issue #6688).
A caller that caught every refusal still catches it. Adding it raised the
minor version to 1.14.

A consumer names it as `dev_org.adapters.gateway:gateway@1`. A change that breaks a
consumer raises the major version and is a manager's issue (MOD-R3).
