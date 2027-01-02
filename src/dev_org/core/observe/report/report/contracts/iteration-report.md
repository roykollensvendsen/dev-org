# Contract `iteration-report`, version 1

Provided by `dev_org.core.observe.report.report` (MOD-R9). Form: a Python
module.

The iteration report of GEN-R6 and GEN-R42: the `Report` model and its
pieces (`Count`, `Ratio`, `Was`, `Need` and the rest), `delivery_totals`
that folds the log into the delivery numbers, and `write_report`,
`read_report` and `report_before` that keep the files under
`iterations/<n>/`. The printed page is `render`, `pull_request_body` and
`render_needs_you`; a line too long for it raises `ReportTextError`.

A consumer names it as `dev_org.core.observe.report.report:iteration-report@1`.
A change
that breaks a consumer raises the major version (MOD-R3).
Version 1.1 offers the printed page from `dev_org.core.observe.report.report`
itself. Its old
address is gone, and no consumer used it any more (issue #2579).
Version 1.2 adds the step-ins: `Report.step_ins`, and `step_ins` in
`report.json`, hold one row per counted step-in with its time (`at`), `issue`
and `kind` (`said`, `answered`, `stopped` or `edited`), oldest first. The
number of rows is the count `operator_step_ins`. In a report written before
this version, or while the log is unreadable, `step_ins` is unknown (`null`).
An approval is no longer counted, and an attempt the operator stopped now is.
Version 1.3 adds `counts` to `report.json`: the four counts of GEN-R42 in
its order, `examples_target`, `open_decisions`, `open_specification_defects`
and `answers_settled_by_the_text`, each a count object whose `value` is
`null` when its source could not be read (BOX-R6). They repeat numbers of
other blocks; reading a report takes them from those blocks.
