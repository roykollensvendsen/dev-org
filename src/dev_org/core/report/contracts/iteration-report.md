# Contract `iteration-report`, version 1

Provided by `dev_org.core.report` (MOD-R9). Form: a Python module.

The iteration report of GEN-R6 and GEN-R42: the `Report` model and its
pieces (`Count`, `Ratio`, `Was`, `Need` and the rest), `delivery_totals`
that folds the log into the delivery numbers, and `write_report`,
`read_report` and `report_before` that keep the files under
`iterations/<n>/`. The printed page (`render`, `pull_request_body`,
`render_needs_you`) is reachable at `dev_org.core.report.text`.

A consumer names it as `dev_org.core.report:iteration-report@1`. A change
that breaks a consumer raises the major version (MOD-R3).

Version 1.1 dropped the printed page's old second address outside this
folder, which only re-exported `text.py`. No consumer named the contract through it,
so the major version stays 1.
