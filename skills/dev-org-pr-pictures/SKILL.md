---
name: dev-org-pr-pictures
description: Put before and after pictures of a change on its pull request, so a reviewer sees what it does without running it. Use for any pull request that changes what a screen, web page or program window shows, in dev-org or in a project dev-org works on. Covers when pictures are needed, taking them of a web page with headless Chromium and of another program with its own capture command, the look (whole windows, a red BEFORE and a green AFTER heading, red boxes round what changed), and where the pictures are kept so they outlive the branch.
last_reviewed: 2026-12-29 (first version, from the composed pictures of issue #5713)
---

# Before and after pictures on a pull request

A reviewer should see what a change does without checking it out. Take the
same views on main (before) and on the pull request's head (after), and put
them in the pull request's description.

## 1. When pictures are needed

- The change alters what a person sees: a screen of the terminal view, a
  web page, a window or panel of another program.
- Not for a change to code, data or text a person reads as text. Paste a
  unified diff in a ` ```diff ` block instead; a picture of text hides the
  change. Pretty-print both sides the same way first (`jq -S .` for JSON).
- Take one view the change should not touch as well, and say it stayed the
  same.

For dev-org's own terminal view nothing needs doing by hand: after a
delivery whose pull request touches `src/dev_org/entries/tui/`, the loop draws every
screen on both sides and comments with one composed picture per changed
screen (`src/dev_org/adapters/gateway/pr_shots/__init__.py`).

## 2. Take the pictures

Keep them in a folder outside the checkout, `<folder>/before/` and
`<folder>/after/`, with the same views, the same size and the same file
names on both sides, so the pairs line up.

**A web page**: headless Chromium captures exactly its window.

    chromium --headless=new --disable-gpu --hide-scrollbars \
      --window-size=1440,<height> --screenshot=<folder>/after/<view>.png <url>

Choose a height that holds the whole page, then open the picture and check
the page's foot is in it: a cut page gives no warning. A change that adds
content makes the page taller, so the after side may need a larger height.

**Another program** (a desktop app, a device's panel, a game): use the
program's own capture command or the project's capture script, and look for
it in the project's guide before inventing one. Capture the whole window,
never a part of it.

**The terminal view**: `uv run python -m dev_org.entries.tui.shots <folder>` in a
checkout of each side draws every screen as an SVG from a fixed demo trace.

## 3. The look

- Whole windows, no close-ups alone: a cut-out loses where on the screen the
  change sits.
- A red BEFORE heading over main's picture and a green AFTER heading over
  the head's, with space between the two.
- A red box round each thing that changed.
- The pictures in the pull request's description, not in a comment, when
  you can edit it. Under them, say in words what differs per view; a reader
  on a phone may not open the pictures.

Dev-org's own composing code draws exactly this look, and is the one place
it is defined: `src/dev_org/adapters/gateway/pr_shots/compose.py` holds the headings,
the colours, the gap between the parts and the boxes, and
`src/dev_org/adapters/gateway/pr_shots/cells.py` finds what changed, cell by cell.
`compose.compose(before, after)` takes the two SVGs of one terminal screen
and returns the composed picture, or nothing when the text is the same. For
a picture it cannot read (a web page or another program), draw the same
headings and boxes with the values `compose.py` names, and never copy that
code into another file. Add a feature there instead when a second kind of
picture needs it.

## 4. Where the pictures are kept

The pull request's branch is deleted after the merge, and the pictures must
stay readable. Take the first way that applies:

1. **Dev-org can write to the repository**: push the pictures to a branch of
   their own, `pr-shots` (the name is `BRANCH` in
   `src/dev_org/adapters/gateway/pr_shots/text.py`), in a folder per pull request and
   head, never to the pull request's branch. Link each by its raw address,
   `https://raw.githubusercontent.com/<owner>/<repo>/pr-shots/<path>`, with
   `?sanitize=true` on an SVG. Guard the branch with a ruleset that refuses
   deletion and force-push, and never remove it in a branch clean-up.
2. **Dev-org cannot write to the repository**: upload the pictures as
   GitHub's own attachments, by dropping them into the description's editor
   in a browser. `gh` cannot upload an image. GitHub keeps an attachment
   with the pull request whatever happens to the branches.
3. **Only as a last resort**, when neither works: a pictures branch in a
   fork. Say in the pull request that the pictures vanish if the fork is
   removed.

Before you publish on a public repository, look at every picture and check
it shows nothing private: a token, an address, a person's name.

## 5. Report

Give the pull request's address, the views that changed and how in words,
and the views that stayed the same.
