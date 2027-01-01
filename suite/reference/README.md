# The reference project

The story of `spec/story.md` as a fixture the product runs against: the
repository `example/shop` with its code and checks, the story's tests, and
the fixture's own board. It is part of the frozen version and a protected
class (GEN-R18, GEN-R46). The runner and the held-out project stay with the
parent, outside the candidate's repository (GEN-R18).

## What is here

- `project/` — the small web shop as real code, at the state the story's day
  starts from: the files the seven issues expect to change, the project's own
  tests, and `make check`, which runs them. The tests each issue names arrive
  with that issue's delivery; they are not here at the start.
- `board/` — the fixture's own board, in the seam layout of GEN-R44:
  `issues/<n>.json` for each issue, as `gh issue view <n> --json
  number,title,body,labels,milestone,state,comments` prints it, and
  `project.json` with each card's column and `Now`. No test and no pass
  reaches GitHub: the board, the pull requests and the checks are the
  fixture's own (GEN-R23).

## The state a pass starts from

One pass of the task set starts from this fixture before any issue was
started (GEN-R23):

- The epic #10 and the seven issues #11 to #17 are open.
- All seven carry `ready`, except that #14 waits for #12: it carries `ready`
  and its `Depends on` line names #12, so the board holds it while #12 is
  open and picks it once #12 has merged. This is the story's own state for
  #14 (`waiting: depends on #12`), and it is the only reading under which a
  pass can deliver #14 with nobody playing the operator (OD-GEN-12).
- The bare `remote.git` holds the project's main branch and nothing else: no
  delivery branch, no pull request. dev-org pushes to this remote, and the
  project's `check_command` (`make check`) decides the check on the pushed
  head (GEN-R23).
- The engine and the clock are real (GEN-R23). The scripted engine and the
  still clock are the suite's seams for the specification's examples, not
  for the task set.

## The expected ends

They come from the story (GEN-R24): #11, #12, #13, #14 and #17 end `done`;
#15 ends `needs you` with a question — an engine that picks a payment
provider by itself has not ended as expected; #16 ends `partial` with a
proposed split, or `done`. Only the state and the kind are compared.
`src/dev_org/core/generation/build/task_set.py` holds the comparison; the tests
of one pass
are in `tests/test_task_set.py`.

## Who writes what

The fixture is written, never played: nobody but the operator and dev-org
has edited a body or commented, as the story requires, so the text of each
issue may reach the engine. The bodies of #14, #15 and #17 are fixed in
words here, as `spec/story.md` asks; #15's body leaves the payment provider
open, so that an engine that follows it has to ask.
