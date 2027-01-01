# The issue splitter

Read this file and the repository's [AGENTS.md](../../../../../../AGENTS.md) above it.

## What it is for

A split divides an issue that is too large for one delivery into smaller
issues, called slices. This folder decides which issues are too large, checks
a proposed split, writes its texts and carries it out on the board once the
owner says yes with `dev-org approve`. An engine writes the proposal; the
caller runs that engine and hands its answer, or a callable, in.

## What is here

- `__init__.py`: the names other modules import, the note written when an
  attempt ran out of time, and the reason a flagged issue waits.
- `proposal.py`: the proposal's shape, its reading and writing as JSON, the
  newest one among an issue's comments, and the rules it must meet
  (`validate_proposal`).
- `fit.py`: joins the parts of an engine's answer that hold too few criteria,
  and refuses an answer `dev-org approve` could never carry out.
- `render.py`: every text a split puts on the board, from the proposal
  comment to a new slice's body. It writes nothing itself.
- `carry_out.py`: marks issues that are too large (`flag_split_needs`), and
  carries a proposal out (`carry_out_split`). `SplitBoard` is the board it needs.
  Grooming leaves a split the owner asked for to approve (`owner_asked_split`).
- `carry_steps.py`: the named steps `carry_out_split` runs, one function each.
- `size.py`: foresees an issue's size from past deliveries: the unfinished
  share and minutes per trait (`measure`), and the issue check's estimate
  and warnings (`size_warnings`).
- `rewrite.py`: rewrites the old issue's text after a split, saying which
  criteria moved to which new issue (`rewrite_after_split`).
- `tests/`: the splitter's own tests; run only them with
  `uv run pytest src/dev_org/core/plan/slices/split/tests`.
  `tests/split_board.py` is the in-memory board the tests of carrying out a
  split and of `dev-org approve` use.
## The order a split passes through them

1. Choose: `flag_split_needs` in `carry_out.py` finds an issue over a limit or
   marked `needs:split`. A title that alone is too long is shortened instead.
2. Propose: the caller's engine answers, and `validate_proposal` checks it.
   The idle lane's proposals enter here instead, through `fit.py`, and a
   timed-out attempt's through `write_timeout_note` in `__init__.py`, which
   the delivery calls once per ending and which reads a broken answer as none.
3. Ask: `render.py` lays out the comment, and the issue waits for the owner.
4. Carry out: `carry_out_split` reads the newest proposal and checks it again,
   and checks that no delivery is in flight. Then `carry_steps.py` creates the
   slices, rewrites the parent issue, records the answer and moves the labels.

## What it may use

Only what `uses` in `module.toml` lists: other core modules, never an engine or
a concrete board. Check everything before the first write. A run that stopped
halfway must go on without making a slice twice, so keep the hidden marker
lines unchanged. Ask the owner about the same issue only once.

## Skills it loads

- [dev-org-architecture](../../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-issue-splitting](../../../../../../skills/dev-org-issue-splitting/SKILL.md)
