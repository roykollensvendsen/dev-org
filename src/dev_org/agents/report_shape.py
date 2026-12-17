"""The shape of the delivery's report as both engines are shown it (issue #1431).

The engine writes ``.devorg/report.json`` at the end of a delivery, and
dev-org reads its sentence fields as lists of strings. The instruction used
to ask only for "plain English sentences", so the session of issue #1387
wrote each field as one string. Both adapters now show the same literal
shape, with each sentence field as a list, from this one place.
"""

from __future__ import annotations

from typing import Final

#: A criterion is met only in the real flow, and an unwired feature says so (issue #1454).
WIRED_RULE: Final = (
    "An acceptance criterion is met only when the feature runs in the real flow, "
    "not only when a test calls it. If nothing calls the change yet, report it "
    "as such: say in `weak_points` that it is not yet wired in, and dev-org files the follow-up"
)

#: The report's literal JSON shape, with every sentence field a list of strings.
REPORT_SHAPE: Final = (
    'a JSON object shaped like `{"schema": "dev-org.engine-report.v1", '
    '"intent": ["..."], "changed": ["..."], "weak_points": ["..."], '
    '"criteria": {"1": "path::test"}}`: `intent`, `changed` and `weak_points` '
    "are each a list of strings, one plain English sentence per string, and "
    "`criteria` maps each acceptance criterion's number to the full "
    f"`path::test` name that proves it. {WIRED_RULE}"
)

#: The reminder sent when a turn ends without the report (t-GH-951/t-GH-963).
REPORT_REMINDER: Final = (
    "You have not written the delivery's report yet. Write `.devorg/report.json` "
    f"in the workspace now: {REPORT_SHAPE}. Do not commit it, and change nothing else."
)
