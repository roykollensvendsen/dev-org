---
name: dev-org-doc-maintenance
description: Maintain dev-org's specification, acceptance criteria, operational documentation, and architecture diagrams as one consistent source set. Use for documentation or diagram changes in this repository, not for ordinary code-only work.
last_reviewed: 2026-12-01 (operator-insight review round, issue #214)
---

# Maintain dev-org documentation

Keep requirements, acceptance evidence, and diagrams consistent. The system specification is authoritative for system behavior; architecture diagrams are derived views and must not introduce new behavior or permissions.

## Before editing

1. Read the relevant section of [the system specification](../../dev-org-specification.md), [system diagrams](../../docs/architecture/system-diagrams.md), and any linked operational protocol.
2. Identify whether the change is normative (changes what the system must do), operational guidance, or explanatory visualization. Put each fact in its authoritative location and link to it instead of copying it.
3. Find all affected references, acceptance cases, and diagram sources. Preserve the decisions and vocabulary already established unless the requested change explicitly revises them.

## Update coherently

- For a normative change, update the specification and a relevant acceptance case in the same change. Increment the specification version when its normative requirements or MVP decisions change.
- Update diagrams when they explain an affected boundary, decision, or data flow. Keep diagram labels short and move detail into adjacent prose. A diagram should make one distinction or flow clear and should not duplicate another view without a clear reason.
- Treat Mermaid and PlantUML files as source. Regenerate checked-in SVGs from PlantUML after changing `.puml`; inspect the rendered image when possible.
- Keep component and port boundaries consistent: ports stay on module edges, inputs and outputs retain their visual convention, and the established top-to-bottom overview remains readable.
- In Mermaid labels, avoid syntax-sensitive punctuation such as semicolons. Keep fenced blocks balanced and use real line breaks or renderer-supported labels rather than literal escaped `\n` text.
- Keep local links valid and use the repository's English terminology consistently.

## Protected-class PR flow (specification and protected surfaces)

Changes to `dev-org-specification.md`, `spec/**`, `suite/**` or `generations/**`
are protected class: the owner or the supervisor merges them, or the loop
where the rig grants the class (`DEV_ORG_AUTONOMOUS_MERGE=specification`).
Run `dev-org check` before opening the PR: a granted loop merges it once green. Label the PR `spec-change` so it is easy to find again. Keep the
merge friction-free (lesson from 2026-12-08, PR #545):

1. **Branch from fresh main** immediately before editing; keep the branch to
   exactly one change (the protected file). Never let other files ride along
   — a mixed branch is a merge-blocker and a review hazard.
2. **Rebase on main once more shortly before asking the operator to merge**
   (more merges land constantly), so checks run on the latest base, and
   **verify `mergeStateStatus=CLEAN`** — not just green checks. Green is not
   CLEAN: the strict branch protection re-runs required checks on the newest
   base, so a stale green means "not mergeable yet" exactly when the operator
   tries.
3. **ADR numbers: check for predictability before taking the next one.**
   Scan `decisions/` for the highest number; the same number must not exist
   in two files (observed 2026-12-08: two ADR-DEV-022s landed together).
4. After the operator merges, clean up: remove the local branch and the
   worktree; the rig's watch already skips protected PRs (the #490 rule).

## Verify and report

Check that every changed local link resolves, specification references point to the correct sections, and changed diagrams render in the available viewer. If a renderer is unavailable, state that limitation and perform a source-level syntax review. Do not claim tests, rendering, or visual inspection that did not happen. Summarize which source documents changed and any unresolved specification decision.

The repo's [parallel work protocol](../../docs/development/work-protocol.md) describes ownership and integration when documentation edits overlap.
