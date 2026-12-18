# Contract `views`, version 1

Provided by `dev_org.core.views` (MOD-R9). Form: Python functions that turn
log records into text.

What a caller may ask of the views: the printed log page, the state of one
issue as the log tells it, and the facts, needs block and next row of one
delivery's tmux window. It is carried by:

- `dev_org.core.views.log_view`: `render`, `selection`, `event_lines`,
  `first_line`, `fold`, `fold_key`, `live_line`, `day_line`, `issue_width`
  and the column widths.
- `dev_org.core.views.issue_state`: `issue_state`, `issue_mark`, `MARKS`,
  `needs_you_count`, `alarm` and `local_time`.
- `dev_org.core.views.needs`: `needs_kind`, `window_options`, and the rows
  the delivery window draws from a delivery's facts.
- `dev_org.core.views.text`: `clean_text`, `moment_short` and `record_text`.

The old addresses `dev_org.core.log_view` and `dev_org.core.tmux_views`
re-export these names, so no caller had to change when they moved.

A consumer names it as `dev_org.core.views:views@1`. A change that breaks a
consumer raises the major version and is a manager's issue (MOD-R3).
