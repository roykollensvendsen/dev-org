---
name: dev-org-doc-maintenance
description: Maintain dev-org's specification, acceptance criteria, operational documentation, and architecture diagrams as one consistent source set. Use for documentation or diagram changes in this repository, not for ordinary code-only work.
last_reviewed: 2026-12-01 (operator-insight review round, issue #214)
---

# Maintain dev-org documentation

Keep requirements, acceptance evidence, and diagrams consistent. The system specification is authoritative for system behavior; architecture diagrams are derived views and must not introduce new behavior or permissions.

## Before editing

1. Read the relevant section of [the system specification](../../dev-org-specification.md), [system diagrams](../../docs/architecture/system-diagrams.md), and any linked operational protocol. For anything the operator sees, read the pages under [`spec/`](../../spec/README.md) first: they win over the document where the two differ.
2. Identify whether the change is normative (changes what the system must do), operational guidance, or explanatory visualization. Put each fact in its authoritative location and link to it instead of copying it.
3. Find all affected references, acceptance cases, and diagram sources. Preserve the decisions and vocabulary already established unless the requested change explicitly revises them.

## Update coherently

- For a normative change, update the specification and a relevant acceptance case in the same change. Increment the specification version when its normative requirements or MVP decisions change.
- On the pages under `spec/`, a rule or example with its identifier and status stands in for an acceptance case. Change it in place and keep its identifier; give a new one the next free number. Mark it `built` only together with the test that proves it, named as `tests/<file>.py::<test_name>`. Where the owner has not decided, add an open decision with a default instead of deciding. When the owner settles one, change it in place to a settled decision with the date, write the pages to the answer, and move it on `spec/open-decisions.md` from the open lists to the settled ones. Then run `python scripts/spec_pages.py --write`, which checks the form and rewrites the counts on the start page; `tests/test_spec_examples.py` fails when they drift.
- Update diagrams when they explain an affected boundary, decision, or data flow. Keep diagram labels short and move detail into adjacent prose. A diagram should make one distinction or flow clear and should not duplicate another view without a clear reason.
- Treat Mermaid and PlantUML files as source. Regenerate checked-in SVGs from PlantUML after changing `.puml`; inspect the rendered image when possible.
- Keep component and port boundaries consistent: ports stay on module edges, inputs and outputs retain their visual convention, and the established top-to-bottom overview remains readable.
- In Mermaid labels, avoid syntax-sensitive punctuation such as semicolons. Keep fenced blocks balanced and use real line breaks or renderer-supported labels rather than literal escaped `\n` text.
- Keep local links valid and use the repository's English terminology consistently.

## Verify and report

Check that every changed local link resolves, specification references point to the correct sections, and changed diagrams render in the available viewer. If a renderer is unavailable, state that limitation and perform a source-level syntax review. Do not claim tests, rendering, or visual inspection that did not happen. Summarize which source documents changed and any unresolved specification decision.

The repo's [parallel work protocol](../../docs/development/work-protocol.md) describes ownership and integration when documentation edits overlap.
