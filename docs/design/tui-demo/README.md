# dev-org top: a demo on made-up data

This is the reference for the real `dev-org top`. The owner tried it on 13 and 14 December 2026 and said it works well. Build the real view to look and behave like this: the same layout, colours, marks, key bar and levels. The real view reads dev-org's own data instead of made-up data. The screenshots in `shots/` show it at 120 columns. This prototype is kept as it was written and is not held to the repository's lint.

A hands-on demo of the planned terminal interface, for trying it out before it is built.
Nothing here talks to dev-org, GitHub or any machine; every action changes made-up state
and shows the command the real tool would run.

Run it in any terminal (gnome-terminal or a tmux pane; resize to see it adapt):

    uv run docs/design/tui-demo/demo.py

Things to try:

- `1`-`6`: org, places, needs you, follow, moves, versions. The top line shows them, with the one you are on lit. `?` lists every key.
- In needs you: `a`/`n` approve or decline; on a failed attempt `r` retries, `h` gives a hint, `s` splits.
- `Enter` / `Esc`: zoom org -> project -> issue -> session, and back.
- `Tab` inside a project: Now, Board, Flow, History, Where, Settings; `Shift+Tab` goes back. On the org page they move between the two tables.
- `M` anywhere: move a session, a group, a hub or the whole org. In the dialog `Tab`
  changes what is moved, `t` the target, `d` is a dry run, `y` moves.
- On places (`2`): `x` makes the selected place stop answering, `u` brings it back.
  Then look at the org (`1`) and follow (`4`).
- `p`/`P`, `l`/`L`, `!`: filter on the next or previous project, the next or previous place (`@` works too), or show only what needs attention. `0` clears every filter.
- `+` / `-`: speed the made-up clock up or down (`-` to zero pauses it).
- Bottlenecks: the org page has a "Not picked" line under the hubs, with how many issues the loop passes over for each reason (yellow: waits for you) and how long a lane has stood free (red after 30 minutes). In a project, the Flow tab lists the reasons; Enter shows the issues behind one, and Enter again opens an issue.
- Stalls: the hubs table has a "last merge" column, red after an hour, with how many deliveries in a row failed (red from three) and ⏸ when the loop paused itself. A paused hub shows a red PAUSED line above "Not picked", and its Flow tab puts the pause first with what frees it; Enter there opens the machines, where free /tmp, disk and memory turn red when low.

## Stats tab (second demo, real data)

`stats_demo.py` tries out a Stats tab next to History, drawn from dev-org's own record (the loop's trace and the pull requests on GitHub), not made-up data. Charts: merges (`v` switches between bars per hour and a curve of the estimated rate right now), pull requests by state, lanes in use, how deliveries end, time in each stage, and why issues are not picked. Three more charts tell whether the work is effective, not only how much of it there is: merged per start (deliveries started, PRs merged, and issues started again), how long main stood red, and how failures were diagnosed (fixed in a PR, cause in an issue, or no cause found). A panel under the chart names the bottleneck and where to look, and its first line sets this window's figures beside the same span just before it. `w` changes the window (24 h, 48 h, 7 days), `r` reads again.

    uv run docs/design/tui-demo/stats_demo.py

Pictures: `shots/stats-*.png`.

## Refreshing the real shots

`shots/real/` holds pictures of the real `dev-org top`, drawn by its picture tests, for a person and the likeness check to compare with the demo. A plain test run saves its pictures in a temporary folder and leaves these alone. To write them anew, set `DEVORG_UPDATE_SHOTS=1`, then commit the changed pictures:

    DEVORG_UPDATE_SHOTS=1 uv run pytest src/dev_org/entries/tui/tests/test_stats_shots.py src/dev_org/entries/tui/tests/test_stats_charts.py src/dev_org/entries/tui/tests/test_stats_checks.py src/dev_org/entries/tui/tests/test_top_real_data.py src/dev_org/entries/tui/tests/test_top_matches_demo.py

## Quality tab (third demo, real data)

The owner approved this demo on 18 December 2026; it is frozen here as it stood at fffa1800 on the branch `devorg/quality-tab-demo`. The real Quality tab of `dev-org top` is built to it, under rules TUI-11 to TUI-17 in `src/dev_org/entries/tui/SPEC.md` and ADR-DEV-040. Change the real tab through its issues (epic #1608), never this demo.

`quality_demo.py` draws numbers that `quality_measure.py` measured in `src/dev_org` at ec02a454, tests left out. Its seven views are chosen with Left and Right: Summary, Modules, Complexity, Layers & cycles, Responsibility, Coverage, and Ratchet & trend. `?` explains the view in front of you.

    uv run docs/design/tui-demo/quality_demo.py
    uv run --with radon python docs/design/tui-demo/quality_measure.py out.json --cov cov.json --history 14

### Decoupling in the Coupling trend (draft, issue #5213)

`quality_draft.py` can draw decoupling in its Coupling trend view. Press `d` there to see propagation cost (ADR-DEV-045). This is the mean share of all modules a module reaches through its imports, in percent. The view draws it per day on main as a line, with a level line at each grade cut of the project's quality profile (A 3, B 5, C 8, D 12 for the default profile). Today's value and grade stand under the chart. `p` moves to the next project, each drawn from its own history and profile. Each project also names the lowest cost it can reach, 100 divided by its module count, so a small project is not read as badly coupled. Press `d` again for the older counts, which the real tab is held to today.

The numbers are in the `propagation` list of `quality-draft.json`. dev-org's come from the last measurement of each day in its quality history. The Rust trial project has one real measurement (3 modules, 55.56 %), and its days before that are made up.

- dev-org: [shots/quality/draft-decoupling-dev-org.svg](shots/quality/draft-decoupling-dev-org.svg)
- Rust trial: [shots/quality/draft-decoupling-rust-trial.svg](shots/quality/draft-decoupling-rust-trial.svg)

Draw the pictures anew with:

    DEVORG_UPDATE_SHOTS=1 uv run pytest src/dev_org/entries/tui/tests/test_quality_draft_decoupling.py
