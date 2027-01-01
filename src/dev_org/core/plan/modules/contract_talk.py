"""Experts on every side agree a contract change before coding (MOD-R10).

Issue #1464: a contract binds the module that provides it and every module
that names it in ``uses`` (MOD-R9). Before anyone codes a change to it, the
manager starts the expert of each of those modules (MOD-R6, through
:class:`ModuleExperts`) and lets them discuss the change for at most
:data:`MAX_ROUNDS` rounds. The providing side drafts; each consumer agrees
or objects. Agreement ends in a written proposal on the issue and one issue
per affected module, the provider's first; lasting disagreement ends in
``needs:human`` with each side's position.

The core knows only the expert contract and plain callables for the board;
the caller injects the engine, the trace and the GitHub writes (ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.plan.modules.module_scope import MODULE_LABEL_PREFIX

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.plan.modules.module_experts import ModuleExperts

MAX_ROUNDS = 3
"""The most rounds a contract discussion may take before a human decides."""

CONTRACT_LABEL = "contract-change"
"""The label that asks for a contract discussion before delivery."""

HUMAN_LABEL = "needs:human"
"""The label an issue gets when the experts still disagree."""

_VERSION = re.compile(r"^\s*version\s*:\s*(\d+)\s*$", re.IGNORECASE | re.MULTILINE)


def _labels(issue: Mapping[str, object]) -> set[str]:
    raw = issue.get("labels") or []
    names: set[str] = set()
    for label in raw if isinstance(raw, list) else []:
        name = label.get("name") if isinstance(label, dict) else label
        if isinstance(name, str):
            names.add(name)
    return names


def needs_talk(issue: Mapping[str, object], changed_paths: Iterable[str] = ()) -> bool:
    """Whether the issue, or a delivery's changed paths, change a contract."""
    if CONTRACT_LABEL in _labels(issue):
        return True
    return any("/contracts/" in f"/{path}" for path in changed_paths)


@dataclass(frozen=True)
class Parties:
    """The modules a contract binds: its provider and each consumer."""

    contract: str
    version: int
    provider: str
    consumers: tuple[str, ...]

    @property
    def ref(self) -> str:
        """The contract as a consumer names it, ``module:name@N``."""
        return f"{self.provider}:{self.contract}@{self.version}"

    @property
    def modules(self) -> tuple[str, ...]:
        """Every affected module, the provider first."""
        return (self.provider, *self.consumers)


def parties(provider: str, contract: str, version: int, uses: Mapping[str, Iterable[str]]) -> Parties:
    """The provider and every module whose ``uses`` names ``provider:contract``."""
    consumers = sorted(
        module
        for module, used in uses.items()
        if module != provider and any(u.partition("@")[0] == f"{provider}:{contract}" for u in used)
    )
    return Parties(contract=contract, version=version, provider=provider, consumers=tuple(consumers))


@dataclass(frozen=True)
class Stance:
    """One expert's answer in one round."""

    module: str
    agrees: bool
    text: str


@dataclass
class Outcome:
    """How a contract discussion ended."""

    parties: Parties
    agreed: bool
    rounds: int
    proposal: str
    version: int
    positions: dict[str, str] = field(default_factory=dict)


def _stance(module: str, answer: str) -> Stance:
    first = answer.strip().split(maxsplit=1)[0].upper().rstrip(":.") if answer.strip() else ""
    return Stance(module=module, agrees=first != "OBJECT", text=answer.strip())


def _question(parties: Parties, change: str, round_no: int, draft: str, objections: list[Stance]) -> str:
    said = "\n\n".join(f"{s.module} objects:\n{s.text}" for s in objections) or "No objection yet."
    return (
        f"Contract discussion round {round_no} of {MAX_ROUNDS} on {parties.ref} "
        f"between {', '.join(parties.modules)}.\nThe change asked for:\n{change}\n\n"
        f"Current draft:\n{draft or '(none yet)'}\n\nObjections so far:\n{said}\n\n"
        "State what your side needs. Start your answer with AGREE or OBJECT."
    )


def _draft_request(parties: Parties, change: str, round_no: int, objections: list[Stance]) -> str:
    return (
        _question(parties, change, round_no, "", objections)
        + " As the provider, write the proposal: the new contract text, a line "
        "'Version: N', what each consumer must change, and the contract tests."
    )


def discuss(experts: ModuleExperts, parties: Parties, change: str, *, asker: str = "manager") -> Outcome:
    """Run at most :data:`MAX_ROUNDS` rounds, then stop every expert."""
    draft = ""
    objections: list[Stance] = []
    last: dict[str, Stance] = {}
    rounds = 0
    try:
        for round_no in range(1, MAX_ROUNDS + 1):
            rounds = round_no
            provider = _stance(
                parties.provider,
                experts.ask(asker, parties.provider, _draft_request(parties, change, round_no, objections)),
            )
            draft = provider.text
            last[parties.provider] = provider
            objections = [] if provider.agrees else [provider]
            for module in parties.consumers:
                question = _question(parties, change, round_no, draft, objections)
                stance = _stance(module, experts.ask(asker, module, question))
                last[module] = stance
                if not stance.agrees:
                    objections.append(stance)
            if not objections:
                break
    finally:
        experts.stop_all()
    match = _VERSION.search(draft)
    version = int(match.group(1)) if match else parties.version
    positions = {module: stance.text.split("\n\n", 1)[0] for module, stance in last.items()}
    return Outcome(
        parties, agreed=not objections, rounds=rounds, proposal=draft, version=version, positions=positions
    )


def comment_body(outcome: Outcome) -> str:
    """The comment that closes the discussion on the issue."""
    p = outcome.parties
    if outcome.agreed:
        return (
            f"## Contract proposal: {p.provider}:{p.contract}@{outcome.version}\n\n"
            f"The experts of {', '.join(p.modules)} agreed after {outcome.rounds} round(s).\n\n"
            f"{outcome.proposal}\n"
        )
    sides = "\n\n".join(f"**{module}:** {text}" for module, text in outcome.positions.items())
    return (
        f"## Contract discussion on {p.ref} did not agree\n\n"
        f"After {outcome.rounds} rounds the experts still disagree; a human decides.\n\n{sides}\n"
    )


def _label_for(module: str) -> str:
    return f"{MODULE_LABEL_PREFIX}{module.rsplit('.', 1)[-1]}"


def _issue_body(outcome: Outcome, module: str, parent: int, depends: int | None) -> str:
    p = outcome.parties
    side = "provides" if module == p.provider else "uses"
    follows = f"{module} follows {p.provider}:{p.contract}@{outcome.version}"
    lines = [
        "## Why",
        "",
        f"{module} {side} the contract {p.provider}:{p.contract}, changed as agreed on issue #{parent}.",
        "",
        "## Acceptance criteria",
        "",
        f"- [ ] 1. {follows} as the agreed proposal on issue #{parent} states.",
        "- [ ] 2. The contract tests the proposal names pass for this module.",
        "",
        f"Contract version: {p.provider}:{p.contract}@{outcome.version}",
    ]
    if depends is not None:
        lines += ["", "## Depends on", "", f"- #{depends}"]
    return "\n".join(lines) + "\n"


def file_module_issues(
    outcome: Outcome, parent: int, create_issue: Callable[[str, str, list[str]], int]
) -> list[int]:
    """One issue per affected module, the provider's first and each consumer's depending on it."""
    p = outcome.parties
    ref = f"{p.contract}@{outcome.version}"
    provider_body = _issue_body(outcome, p.provider, parent, None)
    provider_no = create_issue(f"Provide the agreed contract {ref}", provider_body, [_label_for(p.provider)])
    consumers = [
        create_issue(
            f"Use the agreed contract {ref} in {module}",
            _issue_body(outcome, module, parent, provider_no),
            [_label_for(module)],
        )
        for module in p.consumers
    ]
    return [provider_no, *consumers]


@dataclass(frozen=True)
class Board:
    """The board writes a contract discussion needs, injected by the caller."""

    comment: Callable[[int, str], None]
    add_label: Callable[[int, str], None]
    create_issue: Callable[[str, str, list[str]], int]


def settle(experts: ModuleExperts, parties: Parties, issue: int, change: str, board: Board) -> Outcome:
    """Discuss, post the result on the issue, and file or escalate."""
    outcome = discuss(experts, parties, change)
    board.comment(issue, comment_body(outcome))
    if outcome.agreed:
        file_module_issues(outcome, issue, board.create_issue)
    else:
        board.add_label(issue, HUMAN_LABEL)
    return outcome
