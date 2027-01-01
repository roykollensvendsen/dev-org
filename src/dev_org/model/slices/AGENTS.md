# model/slices

## What it is for

The slice grammar and the checks on an issue body.

A domain folder of the model layer (ADR-DEV-047). Its `module.toml` lists the
sibling domains and lower layers its code may import; each folder inside it keeps
its own guide.

## How to run its tests

`uv run pytest src/dev_org/model/slices/tests`
