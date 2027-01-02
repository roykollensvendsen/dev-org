# dev-org owns its backlog, and trackers show it

A *tracker* is a tool that lists work: GitHub Issues, Redmine or Linear. A
*task* is one piece of work in dev-org's own database. This note plans how
dev-org keeps every task itself, and shows the tasks in whichever tracker the
owner likes. The note moves no code. The work is ordered on the board, not
here.

The owner decided this on 25 December 2026:

- dev-org is fully decoupled from the tracker, and changing tracker is easy.
- A tracker mostly shows what dev-org works on. The owner changes tasks by
  talking to an agent, and rarely edits them in the tracker.
- People outside can still add issues of their own in the tracker.
- The whole history comes along: every task, also the closed ones, and a
  copy to read of every pull request.
- The tasks can be exported in a simple way. This is part of the design, but
  it is not built now.

## What exists today

Read on main at commit `2faf7b1`.

- `BoardAdapter` in `model/contracts/adapter_contracts/board.py` is one contract for all
  trackers. GitHub and local files fit it. The Redmine adapter works on a
  store in memory, not on a real server. There is none for Linear.
- The loop reads the open GitHub issues at each look and picks from them.
- PostgreSQL keeps the dependency graph, filled from the issue texts.
- `Task` in `foundation/state/models.py` has an own ID, title, priority, status,
  criteria and dependencies. It has no text and one external ID.
- `adapters/gateway/migration.py` has an export format, `dev-org.work.v1`, and an
  import that shows what it would do first. No command uses them. The format
  holds title, status, priority, labels and text, but not dependencies.

## Who owns what

| Data | Owner |
|---|---|
| Text, priority, status and dependencies of a task | dev-org's database |
| The number and link of its copy in a tracker | the tracker, kept as a reference |
| An issue somebody outside wrote | that person, until dev-org accepts it |
| Code, pull requests and CI results | the code host, today GitHub |
| The history of tasks | dev-org's database |
| A copy to read of each pull request | the code host owns the original |

The code host is a separate choice from the tracker. The code can stay on
GitHub while the tasks are shown in Linear.

## The tasks are one graph

The tasks and their dependencies are kept as one graph, which dev-org stores
itself. Each task is a node, and the node carries all that describes it: text,
criteria, priority, status, labels and its numbers in the trackers. An arrow
says that one task waits for another, and an epic is a node its parts belong
to. A circle is refused and named.

PostgreSQL stores the nodes and arrows. The graph library in `dev_org.foundation.support.graph`
answers the questions about them: what comes first, what waits for what, and
what a change reaches. It stores nothing and knows nothing about tasks. The
backlog's own rules lie in a layer on top: link two tasks, split one, and
deliver one. The loop, the commands and the terminal view all read this one
graph, and a tracker gets a picture of it.

## Out: a tracker shows the tasks

1. A change is saved in the database, and in the same step a line is added to
   a queue for each connected tracker.
2. A sender works through the queue. When a tracker is down, the line waits
   and the work goes on.
3. Now and then the whole tracker is compared with the database. A copy that
   differs is written again, and the difference is reported.

So a tracker may lag, but it never drifts away for good. An edit made on a
copy in the tracker is reported before it is written over, so nobody loses
text without a trace.

## In: issues from people outside

An issue that dev-org did not make goes to an *inbox*. It is not a task, and
the loop cannot see it.

1. The inbox keeps the text, who wrote it, and where.
2. The owner accepts or declines it, in the terminal view or through an agent.
3. Accepting makes a task with a copy of the text. The task links to the
   issue, and the issue stays its author's: dev-org never rewrites its text.
4. A later edit by the author arrives in the inbox as a new proposal. It does
   not change the accepted task.
5. dev-org writes a comment when the issue is accepted, declined or delivered,
   and closes it in the last two cases.

Text from outside is untrusted. An agent that sums up the inbox gets no tools
that write, and only the owner's yes turns text into work.

## What an adapter must do

An adapter for one tracker does four things: write a copy, read the copies,
read issues made by others, and comment on or close one. It says what the
tracker cannot show, such as dependencies, and that is written into the text
of the copy instead. All adapters pass the same contract tests. Nothing
outside the adapter's folder names a tracker.

## The history comes along

On 25 December 2026 GitHub held 1888 issues, 1754 of them closed, 2392 pull
requests and about 2100 comments. As text that is estimated at some tens of
megabytes, so space is no reason to leave any of it out.

- **Tasks.** Every issue is copied once, closed ones too: text, comments,
  labels, dates, who wrote what, and how it ended. From then on dev-org
  records each change to a task itself, with who made it and when.
- **Pull requests.** The code host still owns them. dev-org keeps a copy to
  read: title, text, comments, reviews, result, and the task it delivered.
  The copy is refreshed while the pull request is open. The code changes are
  in git already and are not copied.
- **Numbers.** Code and documents name issues and pull requests by number in
  thousands of places. Each number stays on its task or pull request for good,
  so an old reference can always be looked up, also without GitHub.
- **In the graph.** A delivered task stays as a node, marked as history. The
  loop, the order and the count of what waits leave it out.
- **Text from outside.** Old comments were written by many people. Each keeps
  its author, and text that is not from the owner or dev-org is marked as
  untrusted. An agent may read it as information and never as an instruction.

The copy can be stopped and started again without making anything twice. It
ends with a count of issues, pull requests and comments on both sides, and
names each one that is missing. What GitHub no longer has, such as a deleted
comment or an earlier wording, cannot be brought along.

## Changing tracker, and exporting

Because the database holds the tasks, a change of tracker moves no work. It
connects one more tracker, fills it, and lets go of the old one:

1. A dry run shows what the new tracker would get, and what it cannot show.
2. The queue fills the new tracker with a copy of every open task. Delivered
   tasks come along only when the owner asks.
3. The comparison finds no difference. Until then both trackers are shown.
4. The old tracker gets no more copies. Its copies stay, with a note that
   says where the work went. Issues still in the inbox are kept.

A task keeps its own ID through all of this, and it remembers its number in
the old tracker, so old links and commits can still be followed.

An export is one file with everything: each task's ID, text, priority, status,
labels and dependencies, its number in each tracker, its history, the copies
of pull requests, and the inbox. It uses
`dev-org.work.v2`, which adds to today's format what that lacks. The same file
serves three needs: a copy to keep, a move to another dev-org, and a way out
to a tool dev-org has no adapter for. It holds no keys or passwords. An export
that is imported into an empty dev-org gives the same tasks, and a test
proves that.

## Order of the work

Each step leaves dev-org able to deliver.

1. The decision record ADR-DEV-046 and the specification, which today say
   GitHub owns the text, priority and status.
2. The database holds whole tasks, filled from GitHub at each look. GitHub
   still decides. A report lists every difference between the two.
   The whole history is copied in this step too.
3. The loop, the commands and the terminal view read the tasks from the
   stored graph.
4. Agents and commands write to the database first, and GitHub gets its copy
   from the queue. From here the database decides.
5. The inbox, with accept and decline.
6. A second tracker on a real server. This proves the decoupling.
7. The export and import commands, and the guided change of tracker.

Step 3 waits until step 2 has reported no difference for some days;
`dev-org backlog differences` is that report, and exits 1 while any task
differs. Step 4 is
the hard one to undo, so a full database backup is saved first. Step 7 can
wait, but steps 2 and 4 must already keep what it needs: the own ID, and one
number per tracker instead of a single external ID.

## Gaps

- dev-org's own rules, commits and pull requests name tasks by GitHub number.
  Whether people should see an own number instead is not decided.
- A pull request closes its issue on GitHub by itself. In step 4 that must
  become a delivery event in the database first.
- Many agents write issues with GitHub's own tool today. They all need a
  dev-org command before step 4, or their edits are written over.
- The database becomes the only full copy, so it needs a tested backup.
