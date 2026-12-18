# Contract `iteration-report`, version 1

Provided by `dev_org.core.report` (MOD-R9). Form: a library.

The iteration report as the rest of dev-org builds, reads and writes it
(GEN-R6, GEN-R7, GEN-R42). `dev_org.core.report` offers the report's shape
(`Report` and its parts), `delivery_totals` that folds the log into the
delivery numbers, `read_report` and `report_before` that read earlier
reports, and `write_report` that writes `report.txt` always and
`report.json` when the report is whole. `dev_org.core.report_text` offers
`render`, `render_needs_you` and `pull_request_body`, the printed page.

A consumer names it as `dev_org.core.report:iteration-report@1`. A change
that breaks a consumer raises the major version and is a manager's issue
(MOD-R3).
