---
id: lessons-not-picked
date: 2026-12-17
found_by: supervisor
category: stall-between-rules
cost: issue #1393 and issue #1394 waited over five hours
issues: [1393, 1394, 1423, 1500]
fixed_by: [1424, 1508]
---

## What happened

Lesson issues filed by the flow diagnosis sat ready and the loop skipped
them, first for having no list of files, then for having no ready label.

## How it was found

The supervisor saw prio:1 lesson issues waiting for hours (issue #1423,
issue #1500).

## What it cost

Over five hours on 17 Dec, and four prio:1 issues waiting on 18 Dec.

## What changed

PR #1424 made a lesson issue name its files; PR #1508 filed it ready for
the loop.

## Did it work

Yes: the lesson issues from 18 Dec on were each closed by a pull request.
