# The rules for who may do what

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.

## What it is for

This folder answers whether a person or an agent may carry out an action. It decides
from fixed rules and never asks a language model. It only answers: it never performs
the action, and the caller must stop on a refusal. A mistake can give too much access.

## What is here

- `__init__.py`: the names other modules may import straight from the folder.
- `engine.py`: the action names, the shape of a `Rule`, and `PolicyEngine`,
  which answers with an `Evaluation`. `ApprovalRegistry` keeps approvals in memory.
- `owner_only.py`: in `OWNER_ONLY_COMMANDS`, what an agent may ask for but only the
  owner may do; `COMMAND_CLASSES` sorts each command into look, talk, steer or decide.
  An engine session never runs steer or decide (DEL-R23); an unlisted one is decide.
- `tests/__init__.py`: marks the folder that holds this module's own tests. Run
  them alone with `uv run pytest src/dev_org/policy/tests`.
- `tests/test_policy_engine.py`: the three answers, delegation, and approvals.
- `tests/test_policy_steps.py`: which step answers each case, and its reason.
- `tests/test_policy_tests_place.py`: these tests lie here, and a change here runs them.

## From a request to an answer

The caller gives `PolicyEngine.evaluate` the actor, role, action, resource and
known facts. The first step that applies gives the answer and its reason:

1. **No rule** names the action: `deny`.
2. **Role not held**: the actor is in `actors`, without this role: `deny`; one not there passes.
3. **Role not allowed**: the rule names roles, and this is not one: `deny`.
   A rule that names no roles lets any role pass.
4. **Missing basis**: a fact in `requires` is absent or false: `deny`.
5. **Approval needed**: the rule has `needs_approval`: `requires approval`.
6. **The rule's own decision**, which can itself be `deny`.

The engine does not look up approvals: step 5 answers the same after one is
given. `ApprovalRegistry.valid` checks one, but no running code calls it yet.

`is_owner_only` is a separate check, made before an agent's command runs. It
does not go through the engine, and no rule can switch it off.

## Rules for a change

- Only `allow` means go. A new caller stops on every other answer.
- Keep the order of the steps; `tests/test_policy_steps.py` here pins each reason.
- The rules in use are not here: `make_policy` in `dev_org.core.delivery` and
  `make_merge_policy` in `dev_org.core.merge` build them.
- `delegate` may only narrow what a role can do, never widen it.

## What it may use

Only `dev_org.state.models`, for the shape of an approval. Never import the
code that asks for a decision; let the caller pass in the facts and the time.

## Skills it loads

- [dev-org-architecture](../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../skills/dev-org-delivery-verification/SKILL.md)
