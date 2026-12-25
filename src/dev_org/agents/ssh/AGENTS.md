# The owner's own ssh machines

Read this file and the repository's [AGENTS.md](../../../../AGENTS.md) above it.

## What it is for

This folder reads the owner's own machines that the loop may reach over ssh,
checks that each one answers, and runs a delivery on one of them. Nothing else
in the engine adapters uses it; the machines door in `machines_choice.py`
chooses it for the commands.

## What is here

- `__init__.py`: the folder's one-paragraph summary; nothing else.
- `ssh_node.py`: reads the ssh machines from the settings, probes them, and
  plans how many deliveries each may take.
- `ssh_lanes.py`: the lanes that send a delivery to a machine and hand it back
  when the machine is lost.
