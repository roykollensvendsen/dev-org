# The issue comment writers

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md)
above it.

## What it is for

dev-org speaks on an issue only on BOARD-R23's occasions, and what it says on
each is the whole first paragraph a phone can show (BOARD-R24). This folder
decides which occasion writes which comment, lays each comment out to its
lines, and posts it together with the label change the kind adds (BOARD-R12).
These comments are often all the owner sees of a delivery, so their words are
the module's, not an engine's.

## What is here

- `__init__.py`: the occasions and kinds (`comment_kind_for_occasion`), the
  shared `post_comment` writer, and the renderers for `question`, both
  `stopped` notes, the `split` format and `answered`.
- `done.py`: the `done` comment of BOARD-E4, one verdict under each criterion,
  ticks the checked boxes, and refuses when the body or its criteria changed.
- `merged.py`: the `merged` comment of GIT-E6 every merge leaves, naming who
  merged, the rule and who approved in its first paragraph (issue #5833).
- `guidance.py`: the `not-a-slice` note of BOARD-R40 and the guidance it
  carries, naming the faults in BOARD-R6 order.
- `inbox.py`: the answer an outside author gets when the owner accepts or
  declines their issue, written once, closing a declined one.
- `out_of_draft.py`: the comment a pull request gets when dev-org takes it out
  of draft (GIT-R20). Callers import it from this file, and it imports
  nothing from the package.
- `operator_comments.py`: which issue comments an attempt carries to the
  engine -- only the operator's since the last question -- and the
  `untrusted_text` record for each one left out (BOARD-R12, DEL-R39).
- `sentences.py`: the sentence helpers every kind is laid out with -- times,
  durations, wrapping and quotes. It imports nothing from the package.
- `tests/`: the module's own tests (issue #6065); run only them with
  `uv run pytest src/dev_org/core/merge/gate/comments/tests`.

## Where a new kind belongs

A comment that words one of BOARD-R23's occasions is a renderer and a posting
function in `__init__.py`, with its opening in `OPENINGS`. A new kind large
enough to be its own job does as `done` and `not-a-slice` do: its file here,
imported back through `__init__.py` so every public name stays importable from
`dev_org.core.merge.gate.comments`. The split proposal's own words stay with the
slice
that owns splitting; this folder keeps only the writer and its formats.

## What it may use

Only what `uses` in `module.toml` lists: the label names, the slice parser,
the verdicts and dev-org's own logins with the untrusted reason
(`board_holds`), all in core's common part. The board is only the
`CommentBoard` contract here; choosing the concrete adapter is the caller's
job (ADR-DEV-011, ADR-DEV-012).

## Skills it loads

- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
