"""The names under which each part of the merge pass's arming counts its seconds (issue #6716).

The whole of arming once counted as one ``arm`` step, 159 to 200 s with 8 to
10 open pull requests, and nobody could tell which part cost the time. Each
part now reports to the pass clock under its own name; ``arm`` keeps only
what is left, such as the backlog backup and the merge service's set-up.
"""

#: Listing the open pull requests and judging each changed one (issue #6683).
LISTING = "arm_listing"

#: The stall watch's reads: each pull request's checks and conflict, the running attempts, the merged issues.
STALL_READS = "arm_stall_reads"

#: Asking reviewers again after a stale review or a fix.
REVIEW_ASKS = "arm_review_asks"

#: The merge service's run, with the stall watch's rules checked on its result.
MERGE_RUN = "arm_merge_run"

#: Every part, in the order the pass runs them.
PARTS = (LISTING, REVIEW_ASKS, STALL_READS, MERGE_RUN)
