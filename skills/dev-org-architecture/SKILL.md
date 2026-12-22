---
name: dev-org-architecture
description: Evaluate architecture decisions in dev-org before and during a change: which layer owns the decision, whether the core depends only on contracts, whether a new abstraction has real consumers, and when a decision becomes an ADR. Use when a change crosses a module/layer boundary, introduces an adapter, port, or service, moves code between modules, or asks whether a design is well-placed.
last_reviewed: 2026-12-15 (run rules of section 9.6, issue #984)
---

# Architecture decisions in dev-org

The repository's architecture is governed by the [system specification](../../dev-org-specification.md)
(section 3: architecture and data ownership), recorded decisions in
[`decisions/`](../../decisions/README.md) (ADRs), and the mechanical guards
in [`tests/test_architecture.py`](../../tests/test_architecture.py). This
skill is the operating procedure for the work that touches those boundaries;
the specification and ADRs are authoritative.

## The layer map

```
state (lowest)  <- policy, agents, gateway, runtime  <- core (highest)
```

- `state/` — domain models, events, the store. Lowest layer; nothing below it.
- `policy/` — the policy engine. Depends on state only.
- `agents/` — engine adapters and the adapter *protocols* (protocol.py).
- `gateway/` — board/Git adapters and the gateway service, plus protocols.
- `runtime/` — sandbox/execution backends.
- `core/` — lifecycle, policy, planning, the delivery runner. Highest layer.

## The three rules (enforced mechanically)

1. **Placement follows responsibility** (ADR-DEV-011): a concrete adapter
   belongs in `gateway/` or `agents/`, never in `core/`. `core/` holds
   lifecycle and policy services and may define adapter *protocols*.
2. **The core depends on contracts, never on concrete adapters**
   (ADR-DEV-012): `core/` may import `agents.protocol` or `gateway.protocol`,
   never `agents.acp`, `gateway.github`, etc. Choosing which engine
   or adapter to run is a caller's job (the CLI, a config, a factory). The
   module graph has no import cycles.
3. **A new abstraction needs documented need and real consumers**
   (specification 3.3): no port, service, or adapter for one hypothetical
   user. Before creating one, name at least two real or simulated users.

Splitting a module that does several jobs, inside its own layer, is the
[responsibility split skill](../dev-org-responsibility-split/SKILL.md).
Cutting a contract that many modules take whole but use little of is the
[narrow contract skill](../dev-org-narrow-contract/SKILL.md).

`tests/test_architecture.py` fails CI on any violation. If you are about to
add a rule to this file, add the test for it in the same change.

## When to stop and evaluate

Ask these questions before a change that crosses a boundary, and stop if
any answer is unclear:

1. **Which layer owns this decision?** The layer that has the context for
   it. A crash-recovery decision belongs in the core's delivery flow; a
   "does this engine commit itself" decision belongs in the engine adapter.
   Coordination lands where the context is, not next to the code it touched.
2. **Does the core know *how* or only *what*?** If the core reads an
   adapter's internals (a capability via `getattr`, a concrete import, a
   git-poll it could not see), the how has leaked upward. The core should
   only know the contract.
3. **Is this an engine- or adapter-specific workaround?** If a change makes
   the core do something because *one* engine behaves a certain way, that
   behaviour belongs in that engine's adapter — not in a core branch. An
   adapter that cannot deliver raises its contract error; the core wraps it,
   never guesses around it.
4. **Is this a premature port?** A new Protocol, service, or adapter with
   one user is a guess with a name. Either find the second user or wait.
5. **Which of the five run rules does it meet, and on which foundation?**
   Section 9.6 of the specification states them (RUN-R1 to RUN-R5). For a
   new part, answer each, and name the foundation the design follows:
   - Does a form check mend what a script can mend before it refuses
     finished work (RUN-R1, mistake-proofing)?
   - Does every exit, a crash or a refusal too, keep the work and give
     back the claim (RUN-R2, crash-only and lease-based systems)?
   - Do its checks run locally in the same isolated setting as continuous
     integration (RUN-R3, hermetic builds)?
   - Does it start or finish deliveries only through the one scheduler
     (RUN-R4, flow and queues, the theory of constraints)?
   - Is each contract it adds a versioned schema with a test on each side
     (RUN-R5, contract tests)?
   - Which delivery metric would show it helped (delivery metrics,
     section 8.3)?

## When a decision becomes an ADR

A decision that costs more to reverse than to take is an ADR **before** the
code that rests on it, in `decisions/ADR-DEV-NNN-short-title.md` with the
form in [`decisions/README.md`](../../decisions/README.md): Status, Context,
Options considered, Decision, Consequences, Related. Add a row to the index
in the same change. The guards in `tests/test_architecture.py` are the
mechanism for the rule the ADR records; the ADR is what a reviewer reads.

## The commonest failure and its fix

The commonest failure is a workaround landing in the wrong layer because it
was next to the code being touched: the A2A adapter in `core/extensions.py`
(shared an issue with the lifecycle), the engine capability read with
`getattr` in the delivery runner (the engine's commit behaviour leaked into
the core), the external force-push workflow (coordination with no context).
Each was fixed by moving the responsibility to the layer that owns it and
adding a guard so it cannot recur. When you catch yourself writing a
workaround, move it to the owner, and add the guard in the same change.

In another project dev-org delivers in, these rules do not travel; follow
[dev-org-host-architecture](../dev-org-host-architecture/SKILL.md) instead.
