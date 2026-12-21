# Contract `iteration-report`, version 1

Provided by `dev_org.core.report` (MOD-R9). Form: a Python module.

The iteration report of GEN-R6 and GEN-R42: the `Report` model and its
pieces (`Count`, `Ratio`, `Was`, `Need` and the rest), `delivery_totals`
that folds the log into the delivery numbers, and `write_report`,
`read_report` and `report_before` that keep the files under
`iterations/<n>/`. The printed page is `render`, `pull_request_body` and
`render_needs_you`; a line too long for it raises `ReportTextError`.

A consumer names it as `dev_org.core.report:iteration-report@1`. A change
that breaks a consumer raises the major version (MOD-R3).
Version 1.1 offers the printed page from `dev_org.core.report` itself. Its old
address is gone, and no consumer used it any more (issue #2579).
