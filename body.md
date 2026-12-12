## Intent

A pull request's own description can drift from the change it describes. Its "What changed" part is the programme that wrote the code speaking from memory of what it meant to do. Research on agent-written pull requests finds descriptions that claim work the change does not contain. A reader who trusts the text without reading the code is then misled. dev-org already knows which files each delivery commit touched, so it can point to the places where the prose and the diff disagree. It does not judge whether the prose is true in any other way.

## What changed

The body of every delivery pull request now carries a small disagreement note inside its details. When the issue declared the files the change was expected to touch, the note lists any changed file outside that list, and any expected file the change left untouched. When the engine's own "What changed" names a file the change did not touch, the note says so in one fixed line. These lines are reporting, never a verdict. A disagreement can neither complete nor fail a delivery by itself. The outcome still rests on the evidence and the checks alone.

## Acceptance criteria

- The details of a delivered pull request name any file the change touched outside the issue's expected files, and any expected file it did not touch. Shown by `test_the_details_say_where_the_files_and_the_change_disagree`.
- When the engine's "What changed" names a file the change did not touch, the pull request says so in one fixed line, and that alone neither completes nor fails the delivery. Shown by `test_what_changed_naming_an_untouched_file_is_reported_and_does_not_complete`, strengthened so a touched file is never reported as a disagreement.

## What a reviewer should push on

- The file-name detection reads words out of prose with a small set of rules: a directory separator, a source or document extension, or a known root-level name. A word that reads as a path where the author meant plain English would produce a false disagreement line. The rules are deliberately conservative, but they are a heuristic.

## How it was checked

The two delivery tests above run the full runner against a real temporary git working copy whose change disagrees with its own description on purpose, and assert the body reads the disagreement correctly. The first was strengthened during this delivery with a negative assertion: a matched, actually-touched file must not be reported as a disagreement. `uv run dev-org check` runs the full project gates on the final tree (ruff, mypy, and the complete test suite), reported by CI on this pull request.

## The details, for whoever maintains this

- The comparison lives in `delivery.py` as the `_disagreement_lines` helper and renders in the `## The details` part of the body; the outcome is untouched by it. A delivery (a run that turns an issue into a merged pull request) here is dev-org's own unit of work.
- The expected files come from the existing `parse_slice(...).expected_files` field. An issue that names no expected files skips the outside and untouched comparisons, since there is nothing to disagree with.

- Made by: dev-org, deepseek-v4-flash-0731, session (see commit trailers)

Closes #668
