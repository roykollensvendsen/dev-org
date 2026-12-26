---
name: dev-org-self-questions
description: The questions dev-org asks itself once a day about the largest loss no open issue covers, and how to add one. Use when a question from the owner has led to an issue, when changing what the daily session asks, or when finding by hand why one cause in `dev-org losses` keeps stopping work. Skip for a fall in the merge rate, which the flow diagnosis skill covers.
last_reviewed: 2026-12-26 (written for issue #4501)
---

# The questions dev-org asks itself

A sum shows where work is lost, not why. From 11 to 25 December dev-org read
"this needs no split" as a failed split 46 times. The owner found the reason
by asking simple questions: how often does this happen, was it the model, and
does it need me at all. dev-org now asks them itself.

Once a day the loop takes the largest cause in `flow.losses` that no open
issue covers. One session reads up to five of its examples and the code that
made the decision, and answers every question below. It may only read: it has
no shell and no editing tool. It is cut after 15 minutes.

## The questions

The session is given this numbered list as it stands here.

1. Did dev-org misread a correct answer? Read what the engine or the tool said
   in the examples, then the code that judged it.
2. Does the cause follow one model or one engine? Compare its counts per model
   with where the work ran.
3. Has it been fixed before, and did that help? Look at the earlier changes and
   at whether the number of stops fell after them.
4. Can the step be removed instead of mended? Say what would be lost without it.
5. Did it need the owner? Say what the owner was asked, and whether dev-org had
   the facts to decide it.
6. How often does it happen, and is it growing? Compare with the 14 days before.
7. Is the message the cause, or only where the work ended? Name the first
   decision that went wrong.

## What the answers become

- **One issue** when every question is answered and a root cause is shown with
  evidence. It is about the root cause, not the message the stops share. One of
  its criteria replays the examples. A body `dev-org issue-check` would refuse
  is not filed.
- **No issue** when no cause can be shown. A guess costs more than no answer.

Either way the trace gets one `flow.self_questions_ended` record. It holds the
outcome, the answers, the tokens and the issue's number when there is one.

## Adding a question

Add a question here when one from the owner has led to an issue, so nobody has
to ask it twice:

1. Do it in the pull request that closes that issue.
2. Write the question so it fits any cause, not only the one the owner asked
   about. "Why did issue #4101 wait?" becomes "What did the work wait for?".
3. Give it the next number, and say in one sentence where to look for the answer.
   Start its later lines with three spaces.
4. If an old question already asks the same, sharpen that one instead.

The next day's session asks the new question; no code changes.

Questions about what dev-org is for do not belong here. They are the owner's.

## Doing it by hand

Run `dev-org losses` and take the largest cause no open issue covers. Answer
the same questions, then file at most one issue, by the rules of the
[backlog skill](../dev-org-backlog/SKILL.md). When the merge rate itself has
fallen, use the [flow diagnosis skill](../dev-org-flow-diagnosis/SKILL.md).
