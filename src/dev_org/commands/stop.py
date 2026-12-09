"""The ``stop`` command: end the loop the one loop lock names (GEN-R35, GEN-R37).

``dev-org stop`` of GEN-R35 is one of the four switch lines; GEN-R37 adds the
whole of dev-org's scope: the plain command of every generation ends the loop,
each generation can stop the other's, and a loop still there after its
deliveries' time limits is ended here when the record proves dev-org started it
(DEL-R36).

The one loop lock, shared by every installed generation in the state folder of
DEL-R28, is that record of ownership. A stop is written only when the lock
names a live process whose start marker matches the record — never a stale
lock or a reused process id (DEL-R36). The request is the shared ``loop-stop``
marker in the same state folder, which a running loop of any generation polls
at each cycle boundary and consumes; an active delivery is allowed to finish
before the loop stops (GEN-R35).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core import loop_lock

if TYPE_CHECKING:
    import argparse


def stop(args: argparse.Namespace) -> int:
    """End the running loop the one loop lock names, when dev-org started it.

    Writes the shared ``loop-stop`` marker only when the lock's record proves
    dev-org started the live process it names (DEL-R36); otherwise nothing was
    stopped. A delivery that is running is allowed to finish at its time limit
    before the loop exits (GEN-R35).
    """
    del args
    if loop_lock.stop():
        print(  # noqa: T201
            "dev-org stop: wrote the stop request; the running loop stops at its next cycle boundary."
        )
        return 0
    print(  # noqa: T201
        "dev-org stop: nothing was stopped; no live loop dev-org started is recorded in the lock."
    )
    return 0
