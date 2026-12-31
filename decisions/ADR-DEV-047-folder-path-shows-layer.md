# ADR-DEV-047: The folder path shows the layer and what a module may import

How it is enforced: until the files move, by
`tests/test_architecture.py::test_every_module_imports_only_the_modules_it_declares`
and `tests/test_architecture.py::test_the_module_graph_has_no_import_cycles`,
which hold today the import rules this record moves into the folders.

The guards that read the layer from the path come with step 1 of the
migration below, and none of them exist yet:
`tests/test_architecture.py::test_a_module_imports_only_its_own_layer_or_lower_by_path`,
`tests/test_architecture.py::test_a_domain_imports_sideways_only_the_domains_it_declares`,
`tests/test_folder_size.py::test_no_folder_grows_past_its_size_limit`,
`tests/test_folder_size.py::test_a_catalogue_entry_imports_no_other_entry`,
and `tests/test_moved_names.py::test_no_code_imports_a_moved_name`.

## Status

Accepted on 2026-12-31 by the owner, who judged the proposed tree on a
picture of it and agreed that the loop may stand still for a few hours
while the files move in one scripted run. The full tree, the table from
every module's place today to its new place, and the scripts that measured
the numbers below are in the research notes of that day.

## Context

dev-org is hard to find your way in. On main at `bdde8ac36` (31.12.2026)
the package root `src/dev_org` holds 74 entries with no visible layer,
`core/` holds 264 entries of which 245 are flat files, and `commands/`
holds 133. The layers exist, but only in the quality profile
(`core/quality/profile.py`): six ranks from the store up to the entry
points, a map from each module to its layer, the paths each layer may
import, and three sublevels inside `core`. A newcomer cannot see any of that
from the folders. The rules of ADR-DEV-011 and ADR-DEV-012 (placement by
responsibility; the core depends on contracts, never on concrete adapters)
are enforced by `tests/test_architecture.py`, and each module folder
declares what it may use in `module.toml` (ADR-DEV-036).

Measured the same day with `dev-org quality --json`:

- 465 modules, 1,506 module-to-module import edges, 0 upward imports,
  0 modules in cycles, propagation cost 4.55 % (grade B under ADR-DEV-045).
- Under the proposed tree (`tree.md`): 859 edges go down a layer, 259 stay
  inside one domain folder, 388 go sideways between domains of one layer
  (in 60 pairs), 0 go up. 35 sideways edges point against the chosen
  domain order, 26 of them in `core`.
- Of 121 folders under `src/dev_org`, 29 hold more than 20 entries and 19
  more than 30; with test and snapshot folders left out, 14 of 73 and 7 of 73.
- 9,161 import statements in `src/`, `tests/` and `scripts/` name a
  `dev_org` module (9,178 lines by grep), plus 973 quoted `"dev_org...."`
  strings (mock targets and the like) and 510 module names in the
  `module.toml` files.
- 50 modules do more than one job by the quality measure; the worst are
  `agents` 25, `core.flow` 23, `gateway` 18, `tui` 18, `core.delivery` 15.

What counts as one module matters for any move.
`core/quality/measure.py::module_of` keys a file by its top-level package or
file; only the folders in the profile's `split` (`core`, `commands`) count
each child as its own module. So if files move into new folders and nothing
else changes, the new folders become the modules.

## Options considered

Import cost counted by `analyse.py` (an AST walk over `src/`, `tests/` and
`scripts/`): statements that name a module whose dotted path changes.

| Option | Import statements changed | Files | Quoted names | What it gives |
|---|---|---|---|---|
| A. Keep it flat, rename the misleading names | only the renamed modules (not counted) | | | Nothing about layers or dependencies; 264, 133 and 74 stay |
| B. Folders by layer only, names kept | 5,807 | 2,003 | 649 | Root falls from 74 to 6; `core/` still 264 flat |
| C'. Domain folders inside `core/` only | 4,579 | 1,743 | 397 | `core/` falls to 7 areas; root stays 74 with no layer |
| **C. Layer folders on top, domain folders inside each layer** | **9,127** | **2,322** | **929** | The path shows layer and domain; a map of 38 names |
| D. Separate packages or repositories | all 9,161, plus packaging and versions | | | Rejected for now by ADR-DEV-036 |

Option C touches nearly every import once. The edits are mechanical (a
rename table applied by a codemod), so the cost is not the typing but the
open pull requests that break on rebase; see Risks.

## Decision

Option C, under these rules.

1. **Six layer folders in a fixed order, bottom first:** `foundation/`
   (state, support, policy), `model/` (today's core-common), `adapters/`
   (agents, gateway, machines), `core/`, `service/` (the composition root),
   `entries/` (commands, TUI, voice, API). `cli.py` stays at the root as
   the console script's entry point. A module may import its own layer or a
   lower one, never a higher one. The profile's stricter paths still hold
   (for example, `entries/` may not reach into `core/` directly).
2. **Domain folders inside each layer, named for what the code does,** not
   by kind: no folder of all `*_wiring` or all `*_door` files. A wiring file
   sits next to what it wires, or at the composition root. Checked against
   the graph: putting the commands' `*_wiring` files in `service/` made 12
   upward imports, so they stay with the verb they wire.
3. **Sideways imports are declared.** Each domain folder's `module.toml`
   lists the sibling domains it may import, like Chromium's DEPS files.
   The domains of a layer are kept in an order, bottom first, chosen so
   that sideways imports point down it (today 353 of 388 do). An import
   against the order needs an allow-list entry and a reason.
4. **Folder size has two tiers, for two jobs.** The numbers are judgement,
   not a sourced standard.
   - *The map you remember* (the root and the level below): about 5 to 7
     entries each, so the whole map is 30 to 50 names in groups. The link
     to short-term memory (Miller 1956, seven plus or minus two; Cowan
     2001, about four chunks) is known background, not checked for this
     record.
   - *Leaf folders you scan on screen*: a warning above 20 entries and a
     failing test above 30. You recognise a name in a list you read once;
     you do not have to remember it. Today's larger folders go on an
     allow-list at today's count, which may only fall.
5. **A catalogue folder may be long and flat** when every entry is a
   self-contained unit of one kind, named after what the user sees, and no
   entry imports another: you look it up by name, as in Linux `drivers/` or
   Buildroot `package/`. `entries/commands/`, one entry per CLI verb, is
   the one catalogue. Today it meets neither condition: 59 of its 133
   modules are not verbs, and 73 import another command. After the move,
   44 imports between verbs remain (`status` alone is imported by 8 verbs);
   they go on a shrinking allow-list.
6. **A move does not change what counts as one module.** Before any file
   moves, the profile learns which folders only group (the six layer
   folders, and the area and domain folders), and `module_of` looks through
   them. A file or package directly inside a grouping folder stays the
   module it was, and its name in the quality history follows a rename
   table.
7. **A module that does many jobs is split by its measured groups only
   where a group reads as one purpose.** Each such group becomes a
   sub-folder with a one-sentence purpose. A group of one file is not a
   folder.

## Consequences

- **Import paths change** for almost every module: `dev_org.core.labels`
  becomes `dev_org.model.names.labels`, and `dev_org.core.ci_rerun` becomes
  `dev_org.core.merge.ci.ci_rerun`. Paths get one or two parts longer.
- **Propagation cost stays comparable, but only with rule 6.** Simulated
  on today's graph: keyed by identity, 465 modules and 4.55 %, the same as
  today. Moved without changing `module_of`, the measure sees 15 modules,
  42.67 % and an import cycle (grade E). Keyed by layer and domain: 36
  modules, 37.19 %, 4 cycles. Keyed by the third folder level: 231 modules,
  19.59 %, 4 cycles. Bigger modules take on the reach of all their members
  and fold separate chains into cycles. Without rule 6, a move would show a
  collapse in quality that the code does not have.
- **Splitting the many-job modules lowers the worst part, not the total.**
  Along the measured groups, `agents` goes from 25 to a worst part of 13
  (23 summed over the parts) and `tui` from 18 to 8 (20 summed). The total
  barely falls, because most groups are single files (in `core.delivery`
  15 of 16 change groups) and the rest comes from big classes inside one
  import group. Only cutting those classes lowers it. A sub-folder inside
  `agents`, `gateway`, `tui` or `state` also changes nothing in the measure
  until the profile counts those sub-folders as modules.
- **Test selection by folder** (ADR-DEV-036, `core/module_tests.py`) can
  use the path: a change in `core/merge/` runs the tests of `core/merge/` and
  of the folders that declare it as a use. The module map
  (`docs/design/module-map.md`), the profile's members and sublevels, and
  the 510 `module.toml` names are rewritten from the same rename table.
- **Git history follows renames** when each move is a pure `git mv` in its
  own commit, with no change beyond the import lines; `git log --follow`
  and blame keep working per file. A commit that moves a file and also
  edits it loses that.
- **A file's layer is visible.** ADR-DEV-011's question "which layer owns
  this?" is answered by where the file sits, and the architecture test
  reads the layer from the path instead of from a hand-kept map.

## Migration: guards first, then one scripted move

0. **Measure first.** Teach the profile the grouping folders and add the
   rename table, with no file moved. Proof: `dev-org quality --json`
   before and after gives the same 465 modules and 4.55 %.
1. **Add the guards before the moves:** the path-layer test, the sideways
   allow-list test (seeded with today's 60 pairs and the 35 edges against
   the order), the folder-size test with today's allow-list, the catalogue
   test with today's 44 verb-to-verb imports, and one general moved-name
   guard. That guard fails on any import or quoted name in the rename table
   and gives the new name. Today each move has its own guard (for example
   `tests/test_delivery_wiring_names.py`), and the test-folder move of
   30.12 left a bridge, `tests/_moved_test_alias.py`, which issue #6042 is
   to remove. This record leaves no such shim behind.
2. **One scripted move, with the loop drained.** A codemod applies the
   rename table to every import line, quoted name and `module.toml` name,
   as pure `git mv` commits per layer folder with no other edits, so
   `git log --follow` keeps each file's history. The loop drains first and
   no delivery is open, so no pull request is left pointing at old names;
   this is how the test folders moved on 30.12. The owner chose this over
   one folder per pull request, which would have broken open pull
   requests again with every move.
3. **Fix the 35 edges against the order** in small pull requests of their
   own, before the move. Most are small rules that
   several areas read (`attempt_count`, `burst_limit`, `issue_line`,
   `model_failures`, `type_only`), and they can move down into `model/`.
4. **Shrink the allow-lists** afterwards, one folder or one verb at a time,
   and split the many-job modules where rule 7 allows.

## Risks

- **Open pull requests break.** With four delivery lanes, a move merged
  while deliveries are open leaves their imports pointing at names that no
  longer exist. A pull request that is green on its old base turns main
  red once merged, as happened with the test move on 30.12. Mitigation:
  move in one run with the loop drained and no delivery open, and run the
  moved-name guard on every pull request afterwards so a stale import
  fails with the new name in the message.
- **An import codemod misses quoted names.** 929 quoted `"dev_org...."`
  strings (mock targets, dynamic imports) need rewriting too, so the
  moved-name guard must scan strings as well as import statements.
- **The domain order is a snapshot.** It was chosen from today's edges. A
  new edge against it is a design question, not just another line for the
  allow-list.
