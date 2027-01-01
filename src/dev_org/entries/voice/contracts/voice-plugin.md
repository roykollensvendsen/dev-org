# Contract `voice-plugin`, version 1

Provided by `dev_org.entries.voice` (MOD-R9). Form: a command.

The voice plug-in as the voice bridge starts it. `python -m
dev_org.entries.voice.plugin` is an MCP server over standard input and output,
started from `plugins/devorg/manifest.json`. It declares nine tools: six
read-only look tools and three steer tools behind a spoken yes. Every
answer is one `dev-org.voice.v1` object (VOICE-R1 to VOICE-R31 in the
specification).

A consumer names it as `dev_org.entries.voice:voice-plugin@1`. A change that
breaks
a consumer raises the major version and is a manager's issue (MOD-R3).
