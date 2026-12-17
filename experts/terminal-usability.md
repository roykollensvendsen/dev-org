# Domain expert: the terminal view's usability

A domain expert works across modules (MOD-R8 in the
[specification](../dev-org-specification.md)). It is thin: it says what it
owns and which skills it loads, and the skills hold the steps.

## Covers

- How `dev-org top` and the other terminal output read to the person who
  uses them: speed of every key, what each screen says, what misleads.
- Modules: `src/dev_org/tui/` (its module expert is that folder's
  `AGENTS.md`), and `src/dev_org/cli_view.py` for widths and colour.

## Skills

- dev-org-tui-responsiveness: every key answers within 0.2 seconds.
- dev-org-tui-walkthrough: use the view in a real terminal and file what
  misleads.
- dev-org-architecture: the view reads documents, never another module's
  inside.

## Does not cover

What the documents the view reads contain; that is their own module's
contract.
