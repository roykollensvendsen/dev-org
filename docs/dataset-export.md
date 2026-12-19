# Exporting the trace as a dataset

Research built on dev-org's numbers should be possible to compute again by
anyone. The trace (`follow.jsonl` in the config folder) holds every pick,
attempt, outcome and merge, but also private things: paths under the
owner's home folder, machine names and addresses, and free text from engine
sessions. `dev-org dataset export --since 2026-12-05 --out dataset` writes a
copy that can be shared into the folder `dataset`, which then holds:

- `events.jsonl`: one event per line, with its type, time, issue, attempt,
  engine, model, outcome, duration, files touched (relative to the
  repository), a machine pseudonym and the pull request number.
- `issues.json` and `prs.json`: one summary entry per issue and per pull
  request.
- `README.md`: the schema version, every field, the dev-org commit that
  wrote the dataset, and how many private values of each kind were removed.

Home paths are cut to repository-relative paths, machine names and IP
addresses become `node-1`, `node-2` and so on, e-mail addresses become
`person-1`, tokens and free text are dropped. Two exports of the same trace
with the same arguments are byte-identical. The real trace changes all the
time, so the page shows the command's help instead of a run:

```console
$ dev-org dataset --help
usage: dev-org dataset [-h] [--since SINCE] [--out OUT] [--trace TRACE]
                       [{export}]

Export the trace as a dataset without private data.

``dataset export --since <date> --out <folder>`` writes events.jsonl,
issues.json, prs.json and a README.md, then lists what it removed.

positional arguments:
  {export}       export: write the trace as a dataset

options:
  -h, --help     show this help message and exit
  --since SINCE  keep events at or after this date or time
  --out OUT      the folder to write the dataset into
  --trace TRACE  the trace to read (default the follow.jsonl in the config
                 folder)

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```
