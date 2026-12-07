# The reference shop fixture

This folder is the invented web shop of the reference story
(`spec/story.md`) at 09:31 CET on 2 December 2026, kept as records the
voice plug-in can answer from. It is a fixture, not the shop's code: the
code and its checks belong to the generations task set.

| File | What it holds |
|---|---|
| `clock.txt` | The set clock: one ISO 8601 time in UTC, 09:31 CET in story time. |
| `board.json` | Every issue of the story as the board holds it, with its state, short name and what waits on the operator. |
| `log.json` | The ordered events of the morning, each with its issue, kind and voice group. |
| `loop.json` | What the loop is doing: its state, since when, and any cause. |
| `sources.json` | The state of the three sources the voice tools read: the log, the board and the engine. |
| `variants/<name>.json` | One named change to the base story. A variant may replace the clock, the loop or a source, patch issues by number, replace the issues or events, or append events. |

The voice plug-in reads this folder with `--simulate` (base story) or
`--simulate <variant>`, for example `--simulate empty` or
`--simulate log-down`. The `whats_new` mark lives outside this folder,
in the state directory the caller gives, so a test never changes the
tracked fixture: its file there is `voice/whats-new.json` with the last
mark, the last answer time and that answer.

A source that cannot be read is written in `sources.json` (or a
variant) with state `unreachable`, the time the loss began in `since`,
the cause in `why`, and the same cause in spoken words in `why_spoken`.
A test that hangs a source copies this folder and edits that one file.
