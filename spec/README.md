# The dev-org specification: start here

This specification describes dev-org from the outside in. What the operator
sees comes first: the command line, tmux, voice from the phone, the board,
commits and pull requests, and the log, each shown with exact examples. The
inside follows from what the outside must show, and it is specified in the
older document. The next generation of dev-org is built from this text and
checked against its examples.

## The parts

| Part | Page | What it says |
|---|---|---|
| Part 1 | [The black box](black-box.md) | dev-org seen from outside: what goes in, what comes out, what the operator does in a day. |
| Shared basis | [Vocabulary](vocabulary.md) | The words, the nine state words and their marks, the handles and the action classes every page uses. |
| Shared basis | [The reference story](story.md) | The small web shop `example/shop` on one morning. Every example on every page comes from it. |
| Part 2 | [The command line](surfaces/command-line.md) | What each daily command prints, its `--json` twin, its exit codes and its errors. |
| Part 2 | [The log](surfaces/log.md) | The one ordered record: one line per fact, the closed list of events. |
| Part 2 | [tmux](surfaces/tmux.md) | The `devorg` session, its windows, the status line, and what dev-org may touch. |
| Part 2 | [Voice from the phone](surfaces/voice.md) | What the operator hears and may do by voice, and the tools behind it. |
| Part 2 | [The board, issues and slices](surfaces/board-and-issues.md) | How an issue is written, which labels steer the loop, and what the board shows. |
| Part 2 | [Commits and pull requests](surfaces/commits-and-pull-requests.md) | Every string dev-org writes on GitHub, and how it merges. |
| Part 3 | [What one delivery promises](delivery.md) | The steps from picked to merged, the limits, and what happens when a step fails. |
| Part 4 | [Iterations and generations](generations.md) | How one round of work goes, and how a new dev-org is built and compared with the old one. |
| Decisions | [Open decisions](open-decisions.md) | Every choice that waits for the owner, with the default the pages are written to, and the ones the owner settled. |
| Today | [What exists today](status.md) | A dated account of what the product really does, against this specification. |
| The inside | [The system specification](../dev-org-specification.md) | Roles, services, state, security and architecture: how dev-org is built inside. |

## Two ways to read it

**The operator, in ten minutes.**

1. Read [the black box](black-box.md). It tells the whole day in one place.
2. Read the examples on [the command line](surfaces/command-line.md) and
   [tmux](surfaces/tmux.md). Skip the rules; the examples show what you
   will see.
3. Read [the open decisions](open-decisions.md). You settled the twelve
   that matter most on 4 December 2026; the page lists them at its end, and
   the other pages are written to them. Of the decisions still open, read
   the few at the top first. Each has a default. Change a default, or leave
   it. When you approve a frozen version, every default you left is taken
   and recorded as "taken by default" (GEN-R3). Mark one `hold` to keep it
   open; the loop then refuses the slices that depend on it.

**An agent that builds.**

1. Read [the vocabulary](vocabulary.md) and [the reference story](story.md)
   first. Every example uses their words, numbers and times.
2. Read the page of the surface you work on, rules and examples both.
3. Read [what one delivery promises](delivery.md). It says what every
   surface reports on.
4. Before you change code in dev-org's own repository, check
   [what exists today](status.md), so you know which part is real. In the
   new repository of a generation's build, that page starts empty, and a
   sentence that starts "Today:" tells what generation 1 does. Read it as
   "In generation 1:"; it binds nothing.

## How to read a rule, an example and a decision

Every rule, example and decision has an identifier. It is defined once
and can be cited from an issue, a test or another page. Rules read
`<PREFIX>-R<n>`, examples `<PREFIX>-E<n>`, decisions `OD-<PREFIX>-<n>`.
The prefix names the page: `CLI` for the command line, `DEL` for a delivery.

**A rule.** This is DEL-R30, from the delivery page, as it stands there.

<!-- not run: a rule quoted from spec/delivery.md, shown as its source -->
```markdown
**DEL-R30** `built` Every delivery must have a working copy of its own. Two
deliveries never share one. See DEL-E11: #12 and #13 run side by side. Proof:
`tests/test_delivery.py::test_two_deliveries_run_side_by_side_in_their_own_worktrees`.
```

The identifier comes first, then the status, then the requirement. "Must"
states what the finished system does. The rule points to its example and to
the test that proves it.

**An example.** This is TMUX-E2, from the tmux page, as it stands there.

<!-- not run: an example quoted from spec/surfaces/tmux.md, shown as its source -->
```markdown
**Example TMUX-E2.** The status line on a phone, 40 columns, in window 13. Status: target.
<!-- not run: target example; the product draws no status line yet -->
(a fence opens here with the word text)
2 need you status loop 12◷ [13●] 15? 16◐
(the fence closes here)
```

The caption names the example, what it shows and its status. It also names
the width when the example shows the narrow form. The marker line says why
the block is not run. The block holds the exact text the operator sees. A
test that proves the example compares the product with this text.

**An open decision.** This is OD-CLI-3, from the command-line page.

<!-- not run: an open decision quoted from spec/surfaces/command-line.md -->
```markdown
> **Open decision OD-CLI-3.** The width of the narrow form.
> Default: 40 columns, chosen automatically below 80.
> Alternative: the width of the operator's own phone terminal, once it is measured.
> Depends on it: CLI-R14, CLI-E2, CLI-E6.
```

The page is written to the default. If the owner picks the alternative, the
rules and examples it names change with it.

**A settled decision.** This is OD-DEL-5, from the delivery page, which the
owner settled.

<!-- not run: a settled decision quoted from spec/delivery.md -->
```markdown
> **Settled decision OD-DEL-5.** The limit on attempts.
> Settled by the owner on 4 December 2026: the default.
> Default: three failed attempts on an issue, each with at most 30 minutes of
> engine time; then the operator is asked. Alternative: no limit, as today; or
> the old specification's three attempts within 60 minutes of model time.
> Depends on it: DEL-R11, DEL-R12, DEL-R14, DEL-E4, DEL-E12, DEL-E16.
```

The line under the question says who settled it, when, and to what, and
the pages are written to that answer. The decision keeps its identifier, so an issue or a
test that cites it still finds it, and it leaves the lists of open
decisions.

**The two statuses.**

- `built`: the product does exactly this today, and a test in the
  repository proves it. A built rule names that test as
  `tests/<file>.py::<test_name>`. A built example is compared by the
  example runner. In a generation's build, that runner belongs to the
  parent generation and runs outside the candidate's reach (GEN-R18).
- `target`: the finished system must do this, and no test proves it today.
  When the product does something else, a sentence that starts "Today:" says
  what it does instead.

Nothing is `built` because it looks done. When no test proves it, it is a
target. What a candidate must not lose is the list of examples marked
`built` in the frozen version (GEN-R20). An example the candidate turns
`built` during its build adds to the suite, never to that list.

## Examples are the contract

An example is the exact text the operator will see. That makes it the
contract between the owner, the builders and the tests.

- A change to what the operator sees is a change to an example, in the same
  pull request. A pull request that changes an output and no example is
  incomplete. In dev-org's own repository such a pull request waits for the
  owner, since the examples are a protected class (OD-GIT-2).
- A rule or an example, with its identifier and status, stands in for an
  acceptance case of the inside document.
- The count of `target` examples is the measured gap between this
  specification and the product. Each target example that becomes `built`
  makes the gap smaller by one.
- A test in the repository,
  [`tests/test_spec_examples.py`](../tests/test_spec_examples.py), checks the
  form of every page. Each identifier must be defined once, and each one
  cited must exist. Each `built` must name a proof that exists. On
  [the open decisions page](open-decisions.md) each open decision must have
  its row. A settled one must say when it was settled, and stand there only
  among the settled ones. The counts below must be the counts the pages
  hold.
- [`scripts/spec_pages.py`](../scripts/spec_pages.py) does the same reading
  by hand. With `--write` it fills in the counts below.

### The counts

What each page holds, by status. The table is written by the script, never
by hand.

<!-- counts:start -->
| Page | Rules built | Rules target | Examples built | Examples target | Open decisions | Settled decisions |
|---|---|---|---|---|---|---|
| [black-box.md](black-box.md) | 0 | 7 | 0 | 2 | 1 | 1 |
| [delivery.md](delivery.md) | 4 | 57 | 0 | 20 | 11 | 2 |
| [generations.md](generations.md) | 0 | 55 | 0 | 19 | 9 | 5 |
| [surfaces/board-and-issues.md](surfaces/board-and-issues.md) | 3 | 48 | 0 | 16 | 8 | 5 |
| [surfaces/command-line.md](surfaces/command-line.md) | 14 | 36 | 2 | 30 | 6 | 1 |
| [surfaces/commits-and-pull-requests.md](surfaces/commits-and-pull-requests.md) | 1 | 33 | 0 | 20 | 6 | 3 |
| [surfaces/log.md](surfaces/log.md) | 20 | 14 | 3 | 16 | 3 | 1 |
| [surfaces/tmux.md](surfaces/tmux.md) | 1 | 31 | 0 | 22 | 6 | 1 |
| [surfaces/voice.md](surfaces/voice.md) | 0 | 36 | 0 | 27 | 3 | 5 |
| **All pages** | **43** | **317** | **5** | **172** | **53** | **24** |
<!-- counts:end -->

## The principles every page follows

Pages cite these by number, for example "(P2)".

- **P1. Outcome first, plain words.** A line makes sense to someone who has
  not read the code. A title, not an identifier alone.
- **P2. Readable on a phone.** Every view has a narrow form within 40
  columns and a standard form within 80. Long text is cut with `…`, never
  wrapped by accident.
- **P3. Truthful.** A view says when and from where its data was read.
  Unknown is a word, never zero or an empty row. What an engine claimed is
  told apart from what dev-org checked.
- **P4. A word and a mark besides the colour.** Colour only adds.
- **P5. What waits on the operator is counted first and listed last,**
  each item with the exact way to answer.
- **P6. One story on every surface.** One piece of work has the same
  handle, state word and summary everywhere.
- **P7. Human first, with a machine twin.** Every read view has `--json`.
  Exit codes are honest. An error says what is wrong, why, and what to do.
- **P8. Examples are the contract.** See the section above.
- **P9. dev-org owns only what it created.** It changes only what it made
  and marked as its own. Tests never touch the operator's live state.
- **P10. Smallest change that fixes the fault.** Today's behaviour stays
  unless a recorded fault or a principle above needs a change. A renamed
  command keeps its old name as an alias for one generation.
- **P11. Where and whose on every row.** A piece of work is written
  `project#issue` wherever more than one project shows, and where it runs
  as `place›machine›lane`, or `hub` alone on the hub. The name is always
  there; a colour for a place only adds (P4).
- **P12. Exceptions first, summaries at scale.** A view lists what failed,
  went quiet or is near its limit first, and sums up the rest in one line.
  Hundreds of machines are counted per place, never listed one per row.
  A view of a hub or the organisation also says why nothing more is
  picked: how many issues the loop passes over for each reason, which of
  those reasons only the owner can clear, and how long a lane has stood
  free. A list of the issues behind a reason is one step in. This is how
  the `idle` event in [the log](surfaces/log.md) shows in a view.
- **P13. One way to zoom.** The views nest: organisation, project, issue,
  session. Enter goes one level in and Esc one level out, and the path
  shows at the top. The filters for a project, a place and exceptions only
  work the same on every level.
- **P14. Every key is a command.** A key in an interactive view runs a
  command that also exists on its own, and the view shows which. Every
  screen has a command that gives the same content as text and as `--json`
  in a fixed, versioned format, for scripts and agents alike (P7).
- **P15. Commands never ask.** `--dry-run` shows what would happen and
  `--yes` does it. What only the owner may do is never done by `--yes`; it
  waits in what needs the owner (P5).
- **P16. A key never surprises.** Tab moves forward and Shift+Tab back
  through the same set, the tabs of one screen or its tables, never to
  another level. A filter key steps forward and the same key with Shift
  steps back, and every key can be typed without AltGr on a Norwegian
  keyboard. The cursor is always on something the owner can see. Enter
  opens the row it is on, or says there is nothing to open. The keys for the
  main views show on every screen, and so do the filters that are on, with
  the one key that clears them all. A step that would be refused says why
  before the key is pressed, not after.

P11 to P16 come from the design draft of the terminal view, worked out with
the owner on 13 December 2026:
[draft 4, with its screens](https://claude.ai/artifact/VRxLd4bEV2k8Pt6Yy1F2S5).
The draft is not a contract. On 13 and 14 December the owner tried a manual
demo of it against made-up data. P16 is what the demo taught: the first
version moved between parts of the screen where the owner expected to go
back, and some keys did nothing. Its screens become examples on a page here
only when a slice builds them. The decision behind
it is [ADR-DEV-030](../decisions/ADR-DEV-030-project-hubs-under-a-parent-org.md).

The pages are written the same way. Sentences average under twenty words,
and none is over thirty. A term is explained before it is leaned on. The
outcome comes before the mechanism, in English only.

## Which text wins

- **What the operator sees:** the pages under `spec/` win. Where the older
  document says something else about an output, a command or a surface,
  these pages apply.
- **The inside:** [the system specification](../dev-org-specification.md)
  stays the reference for roles, services, state and security until it is
  revised. Its opening section says which of its parts these pages replace.
  Where a page sets a rule about the inside, such as where the truth about
  work is kept (DEL-R27), the page's default wins until the owner decides.
- **Policy:** six policy choices where the pages depart from sections 3.3,
  10.2, 10.3, 10.4 and 10.5 of the inside document are listed at the end of
  [what exists today](status.md). Once the owner approves the pages, their
  defaults apply there.
- **What exists:** [what exists today](status.md) says what the product
  really does. Neither specification says that; a "Today:" sentence only
  says where one rule differs.
- **What a new generation inherits:** only what GEN-R14 lists. The work
  protocol, the decision records and the diagrams of this repository are
  not on that list.

## What the owner asked for

The owner's wishes, in English and in short, with the date each was said.
Each points to the rule or decision that answers it. Where a decision goes
against a wish, the table says so, and that decision states the wish. Where
the owner settled it so, the table says when.

| Said on | Wish | Answered by |
|---|---|---|
| 2 December | Only real decisions reach a person; routine choices are made without one. | GEN-R3, OD-GIT-2. OD-BOARD-3 and OD-BOARD-10 go against it, as the owner settled them on 4 December. |
| 2 December | dev-org merges by itself behind gates such as green checks; half-done work never merges. | DEL-R21, GIT-R18, OD-GIT-2. |
| 2 December | Each commit is reviewed, not one long self-review at the end. | OD-GIT-8. It goes against the wish, as the owner settled it on 4 December. |
| 2 December | A planning step before an issue starts. | OD-BOARD-12. It goes against the wish, as the owner settled it on 4 December. |
| 2 December | Routine slices on a cheap model; a stronger engine for planning, hard slices and review. | OD-BOARD-5. Settled with the wish on 12 December: the loop chooses the engine for each task. |
| 2 December | Small commands rather than a dashboard. | OD-BOX-1. |
| 2 December | Sessions that matter run in tmux, where the voice bridge can see them and talk to them. | OD-TMUX-2. It goes against the wish, as the owner settled it on 4 December. |
| 3 December | dev-org builds the next dev-org from this specification, at least as good as the one before. | GEN-R14, GEN-R20, GEN-R22. |
| 3 December | Each round makes the specification, the process and the product better. | GEN-R42. |
| 3 December | The specification describes dev-org from the outside in, with exact examples of each surface, for people and agents alike. | The parts above, and P8. |
| 3 December | The operator talks to dev-org by voice from the phone; whether through the operator's own bridge is not settled. | OD-VOICE-1. |
| 3 December | Much work at once, also on rented machines, for more than one project. | DEL-R15, OD-GEN-8, OD-BOX-2 as settled on 13 December: one hub per project under a parent. |
| 13 December | Many other projects; hundreds of machines; nothing stops when the laptop does; hubs, sessions and groups easy to move, to places the owner chooses. | OD-BOX-2, OD-LOG-6, DEL-R57, DEL-R60, DEL-R61. |
| 13 December | Agents and scripts can do what a person does in the terminal view, through commands and an MCP server. | P14, P15. |
| 14 December | The terminal view works as the demo showed: keys go back where the owner expects. | P16. |
| 14 December | The owner sees the bottlenecks: why the loop picks nothing more, and how long a lane has stood free. | P12. |

A wish that is not in the frozen version waits for the next one.

## How this specification changes

- **It is a protected class.** The specification and its examples are on
  the list of things dev-org never merges by itself (DEL-R22). Every change
  needs the owner's approval. The one exception is a change that only moves
  a rule or example from `target` to `built` together with the test that
  proves it (GEN-R18).
- **Its version moves.** The version number at the top of
  [the system specification](../dev-org-specification.md) is raised with
  every normative change, on any page. A change to wording only, with no new
  or changed requirement, keeps the number.
- **Behaviour and text move together.** A change to what dev-org does
  carries its specification change in the same pull request. The rule or
  example changes, or its status moves from `target` to `built`, with the
  test that proves it.
- **Identifiers stay.** A rule, example or decision keeps its identifier for
  as long as it exists, because issues and tests cite it.
- **Decisions are recorded where they apply.** When the owner settles an
  open decision, its quote becomes a settled decision with the date, and
  the pages that depend on it are written to the answer. In the same pull
  request it leaves the open lists of
  [the open decisions page](open-decisions.md) for the list of settled
  ones at its end. When the owner approves a frozen version, every open
  decision the owner has not changed or marked `hold` takes its default,
  recorded as "taken by default" (GEN-R3).
