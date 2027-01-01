# Contract `views`, version 1

Provided by `dev_org.core.observe.views.views` (MOD-R9). Form: Python functions
that turn
log records into text.

What a caller may ask of the views: the printed log page, the state of one
issue as the log tells it, and the facts, needs block and next row of one
delivery's tmux window. It is carried by:

- `dev_org.core.observe.views.views.log_view`: `render`, `selection`,
  `event_lines`,
  `first_line`, `fold`, `fold_key`, `live_line`, `day_line`, `issue_width`
  and the column widths.
- `dev_org.core.observe.views.views.issue_state`: `issue_state`, `issue_mark`,
  `MARKS`,
  `needs_you_count`, `alarm`, `local_time`, `is_known` and
  `is_sign_of_life`.
- `dev_org.core.observe.views.views.needs`: `needs_kind`, `window_options`, and
  the rows
  the delivery window draws from a delivery's facts.
- `dev_org.core.observe.views.views.text`: `clean_text`, `moment_short`,
  `record_text`,
  `display_width`, `cut_right`, and the truth bar's `log_reading`,
  `LogReading`, `truth_bar`, `filled_bar` and `LOG_STALE_AFTER_S`.
- `dev_org.core.observe.views.views.windows`: the delivery window
  (`render_delivery_window`,
  `delivery_layout`, the seen and checked rows), the status line
  (`status_line`, `StatusWindow`, `doubled`), `opens_window`,
  `delivery_ended`, `ViewLoop`, `in_place_frame` and `REDRAW_INTERVAL_S`.
- `dev_org.core.observe.views.views.overview`: the overview (`render_overview`,
  `overview_read_line`), moved out of `windows` by issue #1744.
- `dev_org.core.observe.views.views.idle_need`: `idle_needs`, `open_spell`,
  `waits_on_owner` and `OWNER_WORDS`, the open idle spell as a Needs you
  line when its blocker waits on the owner (issue #3831).

The log page has one address, `dev_org.core.observe.views.views.log_view`: the
file that
passed its names on from outside the views module is gone (issue #2248).
The old `dev_org.core.tmux_views` is gone too: its callers import from
`dev_org.core.observe.views.views` (issue #1595).

A consumer names it as `dev_org.core.observe.views.views:views@1`. A change that
breaks a
consumer raises the major version and is a manager's issue (MOD-R3).
Version 1.1 added `dev_org.core.observe.views.views.overview`, a new place for
names that
were already offered, so it breaks no consumer (issue #1744).
Version 1.2 records that the log page has only its address inside the views
module; the names this contract offers are unchanged (issue #2248).
Version 1.3 adds `dev_org.core.observe.views.views.idle_need`, new names that
break no
consumer (issue #3831).
Version 1.4 adds `is_known` and `is_sign_of_life`, so every reader of the
record store skips an event it does not know the same way (LOG-R33,
issue #5771); they break no consumer.
Version 1.5 adds `display_width` and `cut_right` to the text rules, and
lets `render_overview` take the pane's `width`, so no row of window 0
wraps (TMUX-R10, issue #6005); a caller that leaves `width` out draws as
before.
Version 1.6 lets `ViewLoop` take a `clock`, and its wait after a round
counts the time that round took, so two drawings are never more than
`REDRAW_INTERVAL_S` apart (TMUX-R12, issue #6448); a caller that leaves
`clock` out uses the real one.
Version 1.7 adds the truth bar's names to the text rules, so the delivery
window and the log's live line say the same `ok`, `stale` or `unreachable`
for the same read (TMUX-R12, issue #6451); they break no consumer.
