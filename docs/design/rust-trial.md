# The Rust trial project

Epic #3152 asks dev-org to take one project that is not written in Python the
whole way from an issue to a merged pull request. This note fixes what that
project is, so issue #3155 can start as soon as the Rust tools reach the
check box (issue #3153).

## The repository

- **Repository:** `roykollensvendsen/devorg-rust-trial`, a public GitHub
  repository owned by the operator.
- **Size:** one crate (a Rust package), named `tally`, under 500 lines of
  Rust in total. It is a small command-line word counter: it reads text on
  standard input and prints counts.
- **Checks:** the three commands dev-org runs before a pull request, in this
  order:
  - `cargo fmt --check`
  - `cargo clippy --all-targets -- -D warnings`
  - `cargo test`
- **Project settings dev-org reads for it:** one table in the operator's
  settings file, `config.toml`, keyed by the repository. Its commands replace
  dev-org's own check for that repository only (issue #3155); every other
  repository, dev-org itself included, keeps `dev-org check`:

```toml
[checks."roykollensvendsen/devorg-rust-trial"]
commands = ["cargo fmt --check", "cargo clippy --all-targets -- -D warnings", "cargo test"]
```

dev-org needs no setting to know the language: it tells a Rust folder by its
`Cargo.toml`, and gives the engine the cargo brief there (issue #3172).

## The slice issues

Each issue below is opened in the trial repository in the slice template
(`.github/ISSUE_TEMPLATE/slice.md`). Issue #3155 delivers **Slice 1** first.

### Slice 1: Count the words on standard input

```markdown
## Why

The crate prints nothing yet, so there is nothing for a user to run.

## Acceptance criteria

- [ ] 1. `tally` prints the number of words read from standard input.
- [ ] 2. A unit test counts the words of an empty, a one-word and a three-word text.

## Expected files

- src/main.rs
- src/count.rs

## Depends on

- nothing
```

### Slice 2: Count lines and characters too

```markdown
## Why

A word count alone does not tell the size of a text.

## Acceptance criteria

- [ ] 1. `tally` prints lines, words and characters on one line, in that order.
- [ ] 2. A unit test covers a text without a final line break.

## Expected files

- src/count.rs

## Depends on

- Slice 1
```

### Slice 3: Choose what to count with a flag

```markdown
## Why

A user who wants only the line count must cut it out of the output by hand.

## Acceptance criteria

- [ ] 1. `tally --lines`, `--words` and `--chars` print only that count.
- [ ] 2. An unknown flag prints a usage line and exits with status 2.

## Expected files

- src/main.rs
- src/args.rs

## Depends on

- Slice 2
```

### Slice 4: Read a file named on the command line

```markdown
## Why

Counting a file today needs a shell redirect.

## Acceptance criteria

- [ ] 1. `tally <path>` counts that file instead of standard input.
- [ ] 2. A missing file prints its path and exits with status 1.

## Expected files

- src/main.rs
- src/args.rs

## Depends on

- Slice 3
```

In the trial repository each `Slice N` above is replaced by that issue's
number once it is opened.

## Resetting the trial

The trial must be repeatable, so its starting state is a tag:

1. The tag `start` marks the commit with the empty crate (a `main` that
   prints nothing, and a passing `cargo test`).
2. To reset: close every open pull request, delete every branch except
   `main`, then `git push --force origin start:main`.
3. Close the four slice issues and open them again from the bodies in this
   note, so each run starts on fresh issue numbers with no comments.
4. Remove the trial's attempt folders under dev-org's work folder.

`python scripts/rust_trial_reset.py` prints steps 2, 3 and 4 as a plan, in
that order, and changes nothing; `--apply` carries them out. For step 4 it
lists every folder under the work folder whose git origin is the trial
repository, and removes only those, never a folder of another repository. It
refuses any other repository and any push to `main` from anything but
`start`, and it reads the slice bodies from the blocks above, so this note
stays the one place they are written.

## Reading back a run

`python scripts/rust_trial_report.py roykollensvendsen/devorg-rust-trial`
reads the trace (`follow.jsonl`, the log of every step dev-org takes) and
prints one line per issue: its number, how many attempts it took, how it
ended (merged pull request, draft, no pull request, or still open), the
minutes from its first pick to that end, and the reason the last attempt
gave when it did not merge. `--json` prints the same facts as one document,
and `--trace` reads another trace than dev-org's own. The script only reads;
it runs neither `gh` nor `git`, so it is safe while a run is still going.

A record counts for the trial when it names the repository in a `repo`
field. Today most trace records name only an issue number, so until the
loop writes the repository on its picks and endings, the report of a real
run stays empty.

## Expected engine use

One run delivers the four slices, one attempt each when nothing fails. An
attempt on a crate this small is expected to take about 5 to 10 minutes of
engine time and well under one million tokens. A whole run is therefore about
40 minutes and up to four million tokens; a run that needs more than twice
that is a finding for epic #3152, not a reason to retry silently.
