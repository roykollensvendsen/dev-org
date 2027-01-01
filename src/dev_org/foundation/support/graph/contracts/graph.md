# Contract `graph`, version 1

Provided by `dev_org.foundation.support.graph` (MOD-R9). Form: Python names.

`Digraph.of(arrows)` makes a graph from a map of node to the nodes it depends
on. A node is any hashable value. A node named only as a target is added. The
graph never changes.

| Name | Answer |
|---|---|
| `arrows` | each node with the nodes it depends on |
| `cycles()` | each group of nodes that depend on each other; a node that names itself is one |
| `closing_cycle(a, b)` | the shortest ring a new arrow `a -> b` would close, as `(a, b, ..., a)`, or `None` |
| `order()` | every node after all it depends on; raises `CycleError` on a cycle |
| `levels()` | 0 for a node that depends on nothing, else one above the highest it depends on |
| `reach(node)`, `reached_by(node)` | all it depends on, and all that depends on it, itself left out |
| `reach_counts()` | how many other nodes each node depends on |
| `connected_groups()` | the groups with no arrow between them, in either direction |

What a caller may rely on:

- The same input gives the same answer in the same order. Nodes in a group come
  in the order they were first named.
- `CycleError.ring` holds the ring, from its first node back to it.
- `UnknownNodeError.node` holds a node the graph does not have.
- No `networkx` object or error is ever handed out.

A consumer names it as `dev_org.foundation.support.graph:graph@1`. A change that breaks a consumer
raises the major version and is a manager's issue (MOD-R3).
