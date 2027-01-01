# The voice module

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.
You should not need much of the rest of the repository.

## What it is for

The voice assistant asks dev-org short questions and gets short spoken
answers: what is running, what needs the operator, what is new. This folder
answers those questions from dev-org's own records, and starts or stops the
loop behind a spoken yes. The voice bridge starts it as a plug-in.

## What is here

- `plugin.py`: the MCP server the bridge starts; declares the nine tools.
- `instruction.py`: the frozen tool declarations and instruction text.
- `look/`: the six look tools; `dev_org.entries.voice.look` names its public parts.
  - `look/service.py`: `LookService`, the six look tools and the whats-new mark.
  - `look/records.py`: a records folder as a snapshot, a lost source masked.
  - `look/limits.py`: how long a tool waits; a late source is lost (VOICE-R29).
  - `look/lines.py`: line two of an issue, as the command line prints it.
  - `look/data.py`: the snapshot data builders, the fields of each answer.
  - `look/news_watch.py`: looks every 30 seconds and hands new news to the bridge.
- `news.py`: the one news item a new need hands the bridge.
- `steer.py`: the three steer tools.
- `records_write.py`: writes a record file whole, so a poll never reads half.
- `steer_facts.py`: reads the facts a steer answer needs out of one snapshot.
- `say/`: turns an answer's fields into the words that are spoken.
  - `say/needs.py`: an open stall's count and line, in the status view's
    words, and which needs are named when the list is cut.
  - `say/news.py`: the words of news that tells several needs, count first.
- `codes.py`: the one-time codes behind a spoken yes.

## What it may use

- `dev_org.foundation.support.identity`, only to check the voice client's token.
- `dev_org.foundation.state.forms`, only for the folder dev-org keeps its state in.

Nothing else in dev-org may be imported here: [module.toml](module.toml)
lists these, and `tests/test_architecture.py` refuses an import it does not
name. Nothing else in `src/` imports this folder.

## Contract

The module offers others its contract `voice-plugin@1`, written in
[contracts/voice-plugin.md](contracts/voice-plugin.md) and listed under
`provides` in `module.toml` (MOD-R9).

## Skills

- dev-org-delivery-verification: the checks to run before a delivery's PR.

## How to run its tests

<!-- not run: the voice tests run with the suite -->
```
uv run pytest src/dev_org/entries/voice/tests/test_voice_look.py src/dev_org/entries/voice/tests/test_voice_say.py src/dev_org/entries/voice/tests/test_voice_steer.py src/dev_org/entries/voice/tests/test_voice_news.py
uv run ruff check src/dev_org/entries/voice
uv run mypy src/dev_org/entries/voice
```
