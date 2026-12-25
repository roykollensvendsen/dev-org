# Trying one graph library on the code and on the backlog

This is a prototype for the plan in
[the graph library note](../../docs/design/graph-library.md). It answers one
question: does the same small library work for both graphs? It is not part of
dev-org, nothing imports it, and it is not meant for main.

- `digraph.py` is the general library: nodes, arrows, questions and changes.
- `code_area.py` puts modules and imports on top of it.
- `backlog_area.py` puts issues and what they wait for on top of it.
- `check_digraph.py` compares the library with slow, obvious answers.

They read only. No source file, issue or stored graph is changed.

## What it showed

Measured on 25 December 2026, on the code at commit `734bbc5` and the 120
issues open that day.

**One library is enough.** Both areas use it as it is. On dev-org's code it
gives the same propagation cost (9.78 percent), cycles (none) and levels as
the code in use today.

**In the code, few imports matter.** Of 1117 arrows between modules, 876 save
less than 0.01 points when removed alone. The largest single saving is 0.41
points, for `core.stall -> core.ci_hold`.

**Cuts affect each other, so measure again after each.** Removing
`service -> loop_wiring` saves 0.25 points alone, but 0.54 after the first cut.
Eight cuts, chosen one at a time, bring the cost from 9.78 to 7.79.
A ranking of single cuts cannot show this.

**Propagation cost cannot judge joining two modules.** It is a share of all
modules, so fewer modules can raise it with no worse coupling. With `a -> b`
and `c` alone, joining `a` and `b` moves it from 44.4 to 50.0. Dividing a
module gets a small bonus for the same reason. The join is better judged by
whether it makes a cycle: 455 of the 1117 possible joins would.

**In the backlog, the arrows are the gap.** The 120 issues have 14 waits
between them. 18 of them name an open epic in a line the parser does not read,
such as `Part of epic #1608.` with a full stop, and nothing says so. With those
read, 66 issues that are no epic still have no wait and no open epic.
Where there are arrows the graph is useful: issue #782 holds seven others, and
delivering it frees three at once. It is waiting for a person.

**Finding the missing waits needs reading, not a search.** A search for phrases
such as "waits for" outside `## Depends on` found none. 132 pairs of issues
name the same file with no order between them. That is a hint that two
deliveries may collide, not proof that one must come first.

**The same title is not proof of the same work.** Four titles are used by more
than one issue. Three of them are lessons, each about its own failures. The
three issues called "The Quality tab shows what decoupling did for deliveries"
do ask for the same thing.

**The engine can stay simple for now.** Times in milliseconds, Python 3.14, the
best of five runs (one run for the largest graph):

| Graph | Question | This library | networkx | rustworkx |
|---|---|---|---|---|
| dev-org's code, 361 modules | order | 0.74 | 0.27 | 0.01 |
| dev-org's code, 361 modules | reach of every node | 0.67 | 6.21 | 1.26 |
| made up, 20,000 nodes | order | 45 | 28 | 1 |
| made up, 20,000 nodes | reach of every node | 87 | not run | 21,590 |

The question asked most, the reach of every node, is fastest here. This library
answers it in one pass; the others were asked once per node, as they offer it.
For the plain questions rustworkx is much faster. Callers see only `Digraph`,
so it can take over inside if a graph grows large enough for that to be felt.

## What it does not show

- Whether a cut is possible in the code, or makes it easier to read.
- How a module should be divided. The best case assumes that what the callers
  use needs no imports of its own, which is seldom true.
- Saving to the store, and how the loop picks work.
