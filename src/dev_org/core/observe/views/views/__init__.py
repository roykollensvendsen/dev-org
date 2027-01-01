"""The views: the log page and the tmux windows' rows, rendered as text.

- :mod:`dev_org.core.observe.views.views.log_view` prints the log page (LOG-R10 to LOG-R23).
- :mod:`dev_org.core.observe.views.views.issue_state` reads an issue's state and the
  operator's open asks from the log's events.
- :mod:`dev_org.core.observe.views.views.needs` builds the needs-you rows and the next
  row of one delivery's tmux window, from the facts
  :mod:`dev_org.core.observe.views.views.needs_facts` gathers.
- :mod:`dev_org.core.observe.views.views.text` holds the text and clock rules the tmux
  window's parts share.
- :mod:`dev_org.core.observe.views.views.windows` draws the status line and offers the
  delivery window's names, whose rows
  :mod:`dev_org.core.observe.views.views.delivery_window` draws.
- :mod:`dev_org.core.observe.views.views.overview` draws the overview (window 0).
"""
