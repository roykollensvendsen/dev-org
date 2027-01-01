"""Tell an ACP engine to go on when it ends its turn early with work left (issue #3367).

An OpenCode attempt on issue #3296 ended its own turn after 238 of 1031
seconds with nothing changed, and the delivery failed with "engine made no
change". Claude Code's sessions already had a guard against that, but it runs
in a hook only that engine offers. Over the agent client protocol the end of a
turn is the reply to the prompt, so this module asks the same guard there and
sends its answer as the next prompt of the same session.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from dev_org.adapters.agents.stop_guard import MIN_LEFT_S

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from dev_org.adapters.agents.stop_guard import StopGuard

#: Ends that are no early stop: the turn was cancelled, or the model refused it.
_FINAL_STOPS: Final = frozenset({"cancelled", "refusal"})


async def prompt_until_done(
    send: Callable[[str], Awaitable[Any]],
    brief: str,
    guard: StopGuard,
    record: Callable[[str], None],
) -> Any:
    """Send the brief, then each reason the guard gives to go on; return the last reply.

    ``send`` prompts the one open session and returns when its turn ends;
    ``record`` journals each reason sent. A turn given no more time than the
    guard always lets end, such as a short hand-back, is never sent on.
    """
    reply = await send(brief)
    if (guard.budget_s or 0) <= MIN_LEFT_S:
        return reply
    while getattr(reply, "stop_reason", None) not in _FINAL_STOPS:
        reason = guard.block_reason()
        if reason is None:
            break
        record(reason)
        reply = await send(reason)
    return reply
