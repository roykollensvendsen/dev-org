# Foundations for a swarm of agents

This note collects the theory that should shape how dev-org's agents work
together once modules own their folders (ADR-DEV-036, section 3.5 of the
specification). It is a starting point for the swarm's laws, not the laws
themselves. They are written into the specification once the pilot on the
terminal view has produced the first real graph of how modules talk.

The owner's question on 15 December was whether dev-org could grow from a
hierarchy into a swarm, where no manager directs the work and the whole
still acts as one, and what rules would make that work.

## The short answer

A swarm and a hierarchy are not opposites. The systems that work best mix
them. Ownership and rights stay hierarchical, because safety needs a
fixed answer to "who may change this". Who works on what, and who asks
whom, can be a swarm, coordinated through a shared environment and a few
local rules that machines enforce. dev-org is already partly a swarm. Its
agents never talk to each other, yet they coordinate through the board,
the claims on issues, the trace, the tests and the merge gate.

## The theories, and what each means for dev-org

### Stigmergy: coordination through traces in a shared environment

Grassé coined the word in 1959 for how termites build mounds with no plan.
Each termite reacts to what earlier termites left behind. Heylighen (2016)
argues this is a general mechanism, and names open-source software and
Wikipedia as human examples. An agent does not need to know the others.
It needs an environment that shows the state of the work.

For dev-org: the board, the claims, the labels, the trace and the test
results are that environment. The rule that follows is that every
coordinating fact lives in the environment, never only in one agent's
memory. An agent that learns something others need writes it to the board
or the trace.

### Local rules give global order: Reynolds' boids

Reynolds (1987) produced lifelike flocks from three rules each bird
follows about its near neighbours: keep apart, match heading, stay close.
No bird sees the flock. Bonabeau, Dorigo and Theraulaz (1999) show the same
pattern in ant colonies and in algorithms built on them.

For dev-org: the laws should be few, local and checkable by a machine. A
law an agent cannot check from where it stands will not hold in a swarm.

### Ostrom: governing a shared resource without a central ruler

Ostrom (1990) studied communities that kept fisheries, forests and water
systems healthy for centuries without a state or a market in charge. She
found eight design principles they share:

1. Clear boundaries: who may use the resource, and what it is.
2. Rules that fit local conditions.
3. Those affected by the rules can take part in changing them.
4. Monitoring by people accountable to the users.
5. Graduated sanctions: a first fault costs little, repeats cost more.
6. Cheap, fast ways to settle conflicts.
7. The right to organise is respected by outside authorities.
8. Nested enterprises: the same principles at each level.

For dev-org, the shared resource is the codebase and its main branch. Most
principles already have a mechanism. Module folders and claims are the
boundaries, and the trace and CI do the monitoring. Refusals that grow
with repeats are a graduated sanction, and the owner keeps the outside
authority. What is missing is principle 3: agents cannot yet propose a
change to the rules they work under. They should be able to file a rule
change as an issue that the owner or the manager decides.

### Beer's Viable System Model: each part can live on its own

Beer (1972, 1979) describes any organisation that survives as five
functions: operations, coordination between them, control, intelligence
about the outside, and identity. The same five repeat inside each part,
so a part can survive if its parent fails.

For dev-org: a module that owns its folder, tests and agent file is a
viable part in this sense. It should run, test and be worked on alone.
The manager's role is coordination and control between modules, not doing
their work.

### Simon and Parnas: nearly decomposable systems and hidden information

Simon (1962) observed that complex systems which evolve quickly are
"nearly decomposable". Interactions inside a part are strong and frequent,
and between parts weak and rare. Parnas (1972) turned this into a design
rule: each module hides a decision that is likely to change, behind an
interface.

For dev-org: this is the measure of a good module boundary. Agents inside
a module should talk often, and agents across modules seldom and only
through the contract.

### Conway's law and its mirror

Conway (1968) observed that a system's structure copies the communication
structure of the organisation that builds it. MacCormack, Rusnak and
Baldwin (2012) found the effect in real software: loosely coupled
organisations produced markedly more modular code than tightly coupled
ones.

For dev-org: the agents' communication graph will become the code's
dependency graph. To keep the code loosely coupled, the conversation
between agents must be loosely coupled too, which is what MOD-R6 asks.

### Open-source development: a working human swarm

Raymond (1999) contrasts the cathedral, built by a small group to a plan,
with the bazaar, where many contributors pick their own work and review
keeps quality. Large projects such as the Linux kernel combine both: anyone
may propose, and a tree of maintainers decides for each subsystem.

For dev-org: proposing should be open to every agent. Accepting is bound to
ownership, through tests, review and the merge gate.

### Multi-agent language-model systems: what fails in practice

Cemri and others (2025) studied many failed runs of multi-agent systems
built on language models. They grouped the failures into three kinds:
poor specification and design, misalignment between agents, and weak
checking of the result. Anthropic (2025) describes a research system where
a lead agent starts subagents in parallel. It reports that parallel agents
help most on broad tasks that split cleanly, that they spend far more
tokens, and that tasks needing shared context or tight dependencies suit
them poorly.

For dev-org: a swarm pays only where the work splits along module
boundaries. Every agent needs an exact task, and a machine must check the
result. These are dev-org's issue grammar and its checks.

## Candidate laws for the swarm

These follow from the theories above. They are a draft. The pilot's graph
decides which are needed and how they are measured.

1. **Everything that coordinates lives in the shared environment**, on the
   board or in the trace, never only in one agent (stigmergy).
2. **One agent holds a piece of work at a time**, through a claim that
   expires (boundaries; this exists).
3. **An agent changes only what it owns**, and asks the owner of anything
   else (MOD-R3, MOD-R6).
4. **Talk across a boundary goes through its contract**, and the trace
   records it, so the graph of real talk can be compared with the declared
   graph (Simon, Conway).
5. **A machine checks every result before it counts** (the merge gate;
   checking was the third failure kind in Cemri and others).
6. **Faults cost more each time they repeat** (Ostrom's graduated
   sanctions; this exists for refusals).
7. **Any agent may propose a rule change**, as an issue for the owner or
   the manager (Ostrom's principle 3; missing today).
8. **The same laws hold at every level**: module, subsystem and hub
   (Ostrom's principle 8, Beer's recursion).

## Two graphs, not one tree

Folders show ownership as a tree. A swarm needs a network. dev-org can
draw two graphs from data it will hold:

- **The declared graph**: modules and the modules each may use (MOD-R2).
- **The graph of real talk**: which experts asked which, how often, and
  which code was read across a boundary (MOD-R6).

Where the two differ, a boundary leaks or sits in the wrong place. That
difference is the measure the swarm's laws should be tuned against. The
graph view in issue #550 can draw both.

## Sources

- Anthropic (2025). How we built our multi-agent research system. Anthropic
  engineering blog.
- Beer, S. (1972). Brain of the Firm. Allen Lane. And (1979). The Heart of
  Enterprise. Wiley.
- Bonabeau, E., Dorigo, M. and Theraulaz, G. (1999). Swarm Intelligence:
  From Natural to Artificial Systems. Oxford University Press.
- Cemri, M. and others (2025). Why Do Multi-Agent LLM Systems Fail?
  arXiv:2503.13657.
- Conway, M. E. (1968). How do committees invent? Datamation 14(4).
- Grassé, P.-P. (1959). La reconstruction du nid et les coordinations
  inter-individuelles chez Bellicositermes natalensis et Cubitermes sp.
  Insectes Sociaux 6.
- Heylighen, F. (2016). Stigmergy as a universal coordination mechanism.
  Cognitive Systems Research 38.
- MacCormack, A., Rusnak, J. and Baldwin, C. (2012). Exploring the duality
  between product and organizational architectures. Research Policy 41(8).
- Ostrom, E. (1990). Governing the Commons. Cambridge University Press.
- Parnas, D. L. (1972). On the criteria to be used in decomposing systems
  into modules. Communications of the ACM 15(12).
- Raymond, E. S. (1999). The Cathedral and the Bazaar. O'Reilly.
- Reynolds, C. W. (1987). Flocks, herds and schools: a distributed
  behavioral model. Computer Graphics (SIGGRAPH '87) 21(4).
- Simon, H. A. (1962). The architecture of complexity. Proceedings of the
  American Philosophical Society 106(6).
