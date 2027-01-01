# One graph library for the backlog and the code

dev-org works with two graphs. In the *backlog graph* each node is an issue,
and an arrow says that one issue waits for another. In the *import graph*
each node is a code module, and an arrow says that one module imports
another. Both answer the same questions: is there a circle, what comes
first, and what does a change reach?

Today each graph has its own code for those questions. This note plans one
small library that both use, and one new ability: trying a change on the
graph before anybody makes it for real. The note moves no code. The work is
ordered on the board, not here.

The owner chose on 25 December 2026 that the library starts as a folder in
this repository, not as a repository of its own.

## What exists today

Read on main at commit `734bbc5`.

| Question | Backlog graph | Import graph |
|---|---|---|
| Is there a circle? | `find_circle` in `model/board/dependency_graph.py` | `cycles` in `core/observe/quality/quality/measure.py` |
| What comes first? | `order` in the same file | `derived_levels` in the same file |
| What does it reach? | `path` in the same file | `reach` in `core/observe/quality/quality/propagation.py` |
| What if a link goes? | nothing | PR #4221 (issue #4205), open when this was written |

So the need is documented and has two real users, as section 3.3 of the
specification asks of a new abstraction.

On that commit the import graph has 361 modules and no cycle. It is already
a directed acyclic graph. What is left to improve is how far a change
spreads: the propagation cost (ADR-DEV-045), the mean share of all modules
that one module depends on, is 9.78 percent.

## What the library is

The folder is `src/dev_org/foundation/support/graph/`. It imports no other dev-org module, and
its `module.toml` says so with an empty `uses` list, which the architecture
tests enforce. It belongs to the existing `support` layer at the bottom, so
no new layer is added and every layer above may use it.

Its one responsibility: answer questions about a directed graph. It knows
nothing of issues, modules, files, GitHub or the store.

It is a thin front over `networkx`, a well-tried Python package for graphs.
The package does the hard algorithms; the front decides what dev-org sees.

One type, `Digraph`, holds nodes and arrows and never changes after it is
made. A node is any hashable value: an issue number or a module name. An
arrow `a -> b` means "a depends on b", which is what both graphs mean by it
today.

| Part | What it answers |
|---|---|
| `cycles()` | every group of nodes that depend on each other in a ring |
| `closing_cycle(a, b)` | the ring a new arrow would close, or none |
| `order()` | each node after all it depends on; refuses a graph with a cycle |
| `levels()` | how deep each node lies; the nodes of one cycle share a level |
| `reach(a)`, `reached_by(a)` | all that `a` depends on, and all that depends on `a` |
| `reach_counts()` | how many nodes each node depends on, for the whole graph at once |
| `connected_groups()` | the groups with no arrow between them, whichever way arrows point |
| `without_edge`, `with_edge`, `merged`, `split` | a new graph with that one change |

**A cycle is allowed in the graph, and never hidden.** A library that only
accepted acyclic graphs could not show the cycle somebody has to remove.
dev-org measures other projects too, and those may have cycles. Refusing one
is the caller's rule: the backlog refuses a link that closes a circle, as it
does today.

**Numbers on arrows stay with the caller.** The import graph counts imports
per arrow. It keeps those counts in its own table, keyed by the pair of
nodes. The library gets a field for them only when both users need it.

## Rules for the front

The front is what the rest of dev-org will lean on, so it is the part that is
costly to get wrong.

1. **Small, and each part has a caller.** A function enters when code that is
   there needs it, never because `networkx` offers it (specification 3.3).
2. **Nothing of the engine shows.** Callers hand in plain mappings and get
   tuples, sets and dicts back, never a `networkx` object or error. Only one
   file imports `networkx`, and a test refuses it anywhere else.
3. **A graph is a value.** No call changes one, so a trial can never spoil the
   graph it started from.
4. **The same input gives the same answer, in the same order.** `networkx`
   returns some groups as sets, so the front puts them in a fixed order. A
   view or a test then never flickers.
5. **Errors say what to look at.** A graph with a cycle names the ring, and an
   unknown node names the node.
6. **Fully typed**, for any type of node, and checked by `mypy`.
7. **A written contract.** The module provides `graph`, version 1, described in
   `contracts/graph.md` and listed in `module.toml` (MOD-R9). A later change
   to it goes through the contract discussion (MOD-R10).
8. **Tests ask only through the front.** Besides plain examples, answers for
   many small random graphs are compared with a slow, obvious method. The same
   tests then hold if the engine is replaced.

There is no plug-in point for engines. One engine is in use, and the front is
already the one place to change. A choice of engines would be an abstraction
with one user.

These skills guide the work: `dev-org-architecture` for where the folder sits,
`dev-org-narrow-contract` for keeping the front small, and
`dev-org-delivery-verification` for each pull request.

## The area modules on top

The library offers only general changes: add or remove an arrow, merge two
nodes, split a node. What a change *means*, and when it is allowed, differs
between the backlog and the code. So each area has a module of its own on top
of the library. People, commands and the loop call the area module, never the
library's changes directly.

```text
commands, terminal view, the loop
        |                 |
  backlog area        code area         what a change means, and its rules
        |                 |
        +--- dev_org.foundation.support.graph ---+         nodes, arrows, answers
```

Both area modules sit in the existing `core` layer. No new layer is added.

**The backlog area**, in `model/board/dependency_graph.py`, reads issues into a graph
and keeps the graph in the store. A circle is always refused.

| Named change | On the graph | Rule |
|---|---|---|
| link two issues | add an arrow | refused when it closes a circle, and the circle is named |
| deliver an issue | remove the arrows to and from it | only when it closed as completed |
| split an issue | split a node | each part keeps or gets its own arrows; no circle among the parts |

**The code area**, a new file in `core/observe/quality/quality/`, reads imports into a graph.
A cycle may already be there, so it is shown and not refused.

| Named change | On the graph | What is then done in the code |
|---|---|---|
| cut an import | remove an arrow | move the few names that cross, or invert the import |
| join two modules | merge two nodes | join modules that only make sense together |
| divide a module | split a node | divide it by responsibility |

Each named change says which new cycle or upward import it would cause. A cut
also says what it does to propagation cost, measured again after each cut,
because one cut changes what the next is worth. A join is not judged by that
cost: it is a share of all modules, so having fewer of them can raise it. The grades and their limits stay in
`core/observe/quality/quality/` too. Drawing stays in the commands and the terminal view.

The two areas share the library and nothing else. A common "area" interface is
left out, because no caller needs to treat a backlog and a code base alike.

## Trying a change before making it

A change gives a new graph, so the graph before and after can be measured and
compared. In the backlog area an accepted change is then saved. In the code
area the result is a plan with a measured gain, never changed code. The
refactoring is still an ordinary issue and an ordinary pull request. A better
number is not enough: `AGENTS.md` asks that the code also gets easier to read
or change.

A split needs one thing the graph cannot know: which arrows go to which half.
The caller must say it.

A prototype tried this on dev-org's own code and open issues on 25 December
2026. It is on the branch `claude/graph-prototype`, with what it showed.

## What was considered and left out

- **A repository of its own.** It would need releases, and two versions to
  keep in step, before anybody outside dev-org uses it. The empty `uses`
  list keeps the move cheap if that day comes.
- **Writing the algorithms here.** This was the first plan. A trial that put
  `networkx` in place of today's graph code removed 102 lines in five files,
  gave an identical quality document and took the same time. A library of our
  own would be longer than what it saves. The price of the package is 14 MB on
  disk and about 0.12 seconds the first time a command loads it, so it is
  loaded only when a graph is asked for.
- **The `rustworkx` package.** It is far faster for the plain questions, but
  our graphs have hundreds of nodes, not millions. It can replace `networkx`
  behind the front if that changes.
- **`networkx` for the reach of every node.** Asked once per node it took
  6.8 ms on dev-org's code, against 4.1 ms for one pass over the whole graph.
  On a made-up graph of 3600 nodes it was 2.2 seconds against 0.03. So
  `reach_counts()` does the one pass itself.
- **Python's own `graphlib`.** It gives an order and finds one cycle, but not
  reach, levels or all cycles.

## Order and risk

1. The library, with the questions both graphs ask, and tests of its own.
2. The quality measures move over, and every number stays the same.
3. General changes in the library, first used by the ranking of costly imports.
4. The code area's named changes, and a command that tries one of them.
5. The backlog graph moves over, with its present tests unchanged.
6. The backlog area's named changes, first used to clear delivered arrows.

The code comes before the backlog because the work on coupling (epic #3322)
is the first to gain from it. Step 5 needs only step 1, so it may also go
beside the others. The steps belong to that epic.

Steps 2 and 5 replace code and must not change an answer. The check is to
compare the full output of `dev-org quality --json` before and after.
Steps 2 and 3 touch files that issue #3652 and issue #4205 are changing now,
so they wait for both.

The library makes nothing better until step 2 removes the first copy. If the
work stops after step 1, the library should be taken out again. The gain in
lines is small. The larger gain is one tested place for the hard parts.

## Not part of this plan

Three gaps in the backlog graph came up while this was written. Each needs its
own issue, and the second changes how the loop works:

- Few open issues name what they wait for, so the graph has few arrows.
- The loop picks work from the issue texts, not from the stored graph.
- 18 open issues name their epic in a line the parser does not read, such as
  one with a full stop at the end, so those arrows are missing without a word.

One more gap is closed by step 6. The stored graph keeps the arrows of an issue
that has left the open board, while section 3 of the specification says a
delivered dependency's arrow is removed.
