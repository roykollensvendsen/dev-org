"""The three steer tools: answer, say and the loop, behind a spoken yes.

A steer tool works in two steps (VOICE-R16, VOICE-R17). Step one
changes nothing, logs nothing, and returns ``needs_yes`` with the
read-back as ``say`` and a one-time code from :mod:`dev_org.voice.codes`.
Step two is the same tool called with only the code, after a clear
yes: it reads the state again, refuses when the question no longer
fits, otherwise carries the action out, marks the log event as made
by voice, and waits up to five seconds to see the effect there
(VOICE-R19).

Nothing in the decide class is done here (VOICE-R21): no tool exists
for approving, merging, closing, deleting, or stopping one delivery.
Answering a question that waits for a decision is refused as
``decide_class`` with the command to type. A step two the bridge has
not marked as the voice's is refused as ``not_voice`` until the
bridge does (OD-VOICE-6); the marking itself is the bridge's work,
and it arrives here as ``voice_marked``.
"""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.voice.codes import CodeStore, OpenCode
from dev_org.voice.look import LookService, parse_issue
from dev_org.voice.say import build_say, parse_time

if TYPE_CHECKING:
    from pathlib import Path

#: Whether the caller holds a valid voice token: given, or asked each call.
TokenValid = bool | Callable[[], bool] | None

#: The steer tools and the action each one's step one asks for.
STEP1_ACTIONS = {"devorg_answer": "answer", "devorg_say": "say"}
#: How long step two waits to see its effect in the log, in seconds.
SEEN_TIMEOUT_SECONDS = 5.0
#: How long `text` may be and still be read back whole (VOICE-R16).
MAX_TEXT_LENGTH = 160
_LOOP_ACTIONS = ("start", "stop")
_RUNNING_STATES = ("running", "quiet")


def _iso(moment: datetime | None) -> str | None:
    """An ISO 8601 time in UTC, or None."""
    return (
        moment.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z") if moment else None
    )


def _lost_sources(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The sources that cannot be read, in the fixed order."""
    lost: list[dict[str, Any]] = []
    sources = snapshot.get("sources") or {}
    for name in ("log", "board", "engine"):
        source = sources.get(name) or {}
        if source.get("state") == "unreachable":
            lost.append({"source": name, "since": source.get("since")})
    return lost


def _source_states(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The three sources as an answer carries them."""
    sources = snapshot.get("sources") or {}
    return {name: str((sources.get(name) or {}).get("state") or "ok") for name in ("log", "board", "engine")}


def _unreachable_since(snapshot: dict[str, Any]) -> str | None:
    """When the oldest loss still going on began, or None."""
    moments = [
        moment for item in _lost_sources(snapshot) if (moment := parse_time(item.get("since"))) is not None
    ]
    return _iso(min(moments)) if moments else None


def _issues(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The board's issues, epics left in for the caller to refuse."""
    return [issue for issue in (snapshot.get("issues") or []) if isinstance(issue, dict)]


def _find(snapshot: dict[str, Any], number: int | None) -> dict[str, Any] | None:
    """The issue of that number, or None."""
    if number is None:
        return None
    for issue in _issues(snapshot):
        if issue.get("issue") == number and issue.get("state") != "epic":
            return issue
    return None


def _issue_context(issue: dict[str, Any] | None) -> dict[str, Any] | None:
    """One issue as a steer answer's fields name it."""
    if issue is None:
        return None
    raw_needs = issue.get("needs")
    needs = raw_needs if isinstance(raw_needs, dict) else {}
    return {
        "issue": issue.get("issue"),
        "short_name": issue.get("short_name"),
        "title": issue.get("title"),
        "state": issue.get("state"),
        "attempt": issue.get("attempt"),
        "since": issue.get("since"),
        "seen_at": issue.get("seen_at"),
        "needs_kind": needs.get("kind"),
        "needs_asks": needs.get("asks"),
        "needs_since": needs.get("since"),
        "needs_by_voice": bool(needs.get("by_voice")),
        "needs_read_first": needs.get("read_first"),
        "needs_answer_with": needs.get("answer_with"),
    }


def _running(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """What is running, longest-standing first."""
    running = [issue for issue in _issues(snapshot) if issue.get("state") in _RUNNING_STATES]
    running.sort(key=lambda issue: (parse_time(issue.get("since")) is None, str(issue.get("since"))))
    return running


def _ready(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """The ready issues, in pick order: priority, then lowest number."""
    ready = [issue for issue in _issues(snapshot) if issue.get("state") == "ready"]

    def key(issue: dict[str, Any]) -> tuple[int, int]:
        priority = issue.get("priority")
        return (priority if isinstance(priority, int) else 999, int(issue.get("issue") or 0))

    return sorted(ready, key=key)


def _loop_context(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The loop as a steer answer's fields name it."""
    loop = snapshot.get("loop") or {}
    return {
        "state": loop.get("state"),
        "since": loop.get("since"),
        "at": loop.get("at"),
        "cause_spoken": loop.get("cause_spoken"),
        "cause_detail": loop.get("cause_detail"),
        "needs_operator": bool(loop.get("needs_operator")),
        "needs_asks": loop.get("needs_asks"),
    }


def _needs_count(snapshot: dict[str, Any]) -> int:
    """How many things need the operator in these records."""
    count = sum(
        1
        for issue in _issues(snapshot)
        if issue.get("state") != "epic" and isinstance(issue.get("needs"), dict)
    )
    if (snapshot.get("loop") or {}).get("needs_operator"):
        count += 1
    return count


def _first_need(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """The oldest thing that needs the operator, with its kind."""
    waiting = [
        issue
        for issue in _issues(snapshot)
        if issue.get("state") != "epic" and isinstance(issue.get("needs"), dict)
    ]
    waiting.sort(
        key=lambda issue: (
            parse_time((issue.get("needs") or {}).get("since") or issue.get("since")) is None,
            str((issue.get("needs") or {}).get("since") or issue.get("since")),
        )
    )
    if not waiting:
        return None
    issue = waiting[0]
    context = _issue_context(issue)
    assert context is not None  # noqa: S101 - narrowed by the branch above
    context["kind"] = (issue.get("needs") or {}).get("kind")
    return context


def _first_question(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """The first issue in board order with a question waiting."""
    for issue in _issues(snapshot):
        raw_needs = issue.get("needs")
        needs = raw_needs if isinstance(raw_needs, dict) else {}
        if needs.get("kind") == "question":
            return _issue_context(issue)
    return None


def _loop_data(snapshot: dict[str, Any], action: str) -> dict[str, Any]:
    """The loop fields a step-one or already-there answer carries."""
    ready = _ready(snapshot)
    return {
        "action": action,
        "loop": _loop_context(snapshot),
        "running": [_issue_context(issue) for issue in _running(snapshot)],
        "checking_count": sum(1 for issue in _issues(snapshot) if issue.get("state") == "checking"),
        "ready_issues": [_issue_context(issue) for issue in ready],
        "pick": _issue_context(ready[0]) if ready else None,
    }


class SteerService:
    """Answers the three steer tools from the same records as the look tools."""

    def __init__(  # noqa: PLR0913 - the records, their codes, and the two gates
        self,
        service: LookService,
        *,
        codes: CodeStore | None = None,
        token_valid: TokenValid = None,
        voice_marked: bool = True,
        seen_timeout: float = SEEN_TIMEOUT_SECONDS,
        poll_interval: float = 0.1,
    ) -> None:
        """Bind the steer tools to the records the look tools read.

        ``token_valid`` is a callable or a boolean; None means the
        caller holds a valid token. ``voice_marked`` is the bridge's
        marking for this call (OD-VOICE-6).
        """
        self.service = service
        self.codes = codes or CodeStore()
        self.token_valid = token_valid
        self.voice_marked = voice_marked
        self.seen_timeout = seen_timeout
        self.poll_interval = poll_interval

    # -- the gate --------------------------------------------------------

    def _token_ok(self) -> bool:
        """Whether the caller holds a valid voice token."""
        if callable(self.token_valid):
            return bool(self.token_valid())
        return True if self.token_valid is None else bool(self.token_valid)

    def _answer(  # noqa: PLR0913 - one builder for every steer answer shape
        self,
        tool: str,
        outcome: str,
        reason: str | None,
        data: dict[str, Any] | None,
        *,
        now: datetime,
        sources: dict[str, Any],
        unreachable_since: str | None = None,
        code: OpenCode | None = None,
        expires_in: int | None = None,
    ) -> dict[str, Any]:
        """One whole steer answer, its ``say`` built from its fields."""
        answer: dict[str, Any] = {
            "schema": "dev-org.voice.v1",
            "tool": tool,
            "outcome": outcome,
            "reason": reason,
            "simulated": self.service.simulated,
            "read_at": _iso(now),
            "sources": sources,
            "unreachable_since": unreachable_since,
            "data": data,
        }
        if code is not None:
            answer["code"] = code.code
            answer["confirm_with"] = tool
            answer["expires_in"] = expires_in if expires_in is not None else code.remaining(now)
        answer["say"] = build_say(answer)
        return answer

    def _no_token(self, tool: str) -> dict[str, Any]:
        """No valid token: nothing is read (VOICE-R27)."""
        now = self.service.clock or datetime.now(UTC)
        return self._answer(
            tool,
            "not_allowed",
            "no_token",
            None,
            now=now,
            sources={"log": None, "board": None, "engine": None},
        )

    # -- entry point -----------------------------------------------------

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """One steer call: step one with the action, step two with the code."""
        if tool not in ("devorg_answer", "devorg_say", "devorg_loop"):
            msg = f"not a steer tool: {tool}"
            raise ValueError(msg)
        if not self._token_ok():
            return self._no_token(tool)
        if args.get("code") is not None:
            return self._step_two(tool, args)
        return self._step_one(tool, args)

    # -- step one --------------------------------------------------------

    def _step_one(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Ask the question; change nothing and log nothing."""
        snapshot, now = self.service.records()
        sources = _source_states(snapshot)
        since = _unreachable_since(snapshot)
        action = self._requested_action(tool, args)
        lost = _lost_sources(snapshot)
        if lost:
            data: dict[str, Any] = {"action": action, "loop": _loop_context(snapshot)}
            number = parse_issue(args.get("issue"))
            found = _find(snapshot, number)
            if found is not None:
                data["issue"] = number
                data["issue_object"] = _issue_context(found)
            return self._answer(
                tool,
                "unreachable",
                str(lost[0]["source"]),
                data,
                now=now,
                sources=sources,
                unreachable_since=since,
            )
        if tool == "devorg_loop":
            return self._loop_step_one(args, snapshot, now, sources)
        return self._issue_step_one(tool, args, snapshot, now, sources)

    def _requested_action(self, tool: str, args: dict[str, Any]) -> str:
        """The action a call asks for, before it is validated."""
        if tool == "devorg_loop":
            requested = args.get("action")
            return requested if requested in _LOOP_ACTIONS else "start"
        return STEP1_ACTIONS[tool]

    def _issue_step_one(  # noqa: PLR0911 - one refusal per way a step one can miss
        self,
        tool: str,
        args: dict[str, Any],
        snapshot: dict[str, Any],
        now: datetime,
        sources: dict[str, Any],
    ) -> dict[str, Any]:
        """Answer or say, step one: validate, then read back."""
        action = STEP1_ACTIONS[tool]
        number = parse_issue(args.get("issue"))
        if number is None:
            if action == "say":
                candidates = [_issue_context(issue) for issue in _running(snapshot)]
            else:
                candidates = [
                    _issue_context(issue)
                    for issue in _issues(snapshot)
                    if isinstance(issue.get("needs"), dict)
                    and (issue.get("needs") or {}).get("kind") == "question"
                ]
            return self._answer(
                tool,
                "bad_input",
                "bad_input",
                {"action": action, "issue": args.get("issue"), "candidates": candidates},
                now=now,
                sources=sources,
            )
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            return self._answer(
                tool,
                "bad_input",
                "text_empty",
                {"action": action, "issue": number, "text": text if isinstance(text, str) else ""},
                now=now,
                sources=sources,
            )
        if len(text.strip()) > MAX_TEXT_LENGTH:
            return self._answer(
                tool,
                "bad_input",
                "text_too_long",
                {"action": action, "issue": number, "text": text},
                now=now,
                sources=sources,
            )
        found = _find(snapshot, number)
        running = [_issue_context(issue) for issue in _running(snapshot)]
        if found is None:
            return self._answer(
                tool,
                "refused",
                "no_such_issue",
                {
                    "action": action,
                    "issue": number,
                    "text": text,
                    "running": running,
                    "question_waiting": _first_question(snapshot),
                },
                now=now,
                sources=sources,
            )
        context = _issue_context(found)
        if action == "answer":
            needs = found.get("needs") if isinstance(found.get("needs"), dict) else None
            if needs is not None and needs.get("kind") == "question":
                data = {
                    "action": action,
                    "issue": number,
                    "text": text,
                    "issue_object": context,
                    "question": needs.get("asks"),
                    "question_since": needs.get("since") or found.get("since"),
                }
                return self._needs_yes(tool, data, snapshot, now, sources)
            if needs is not None:
                return self._answer(
                    tool,
                    "not_allowed",
                    "decide_class",
                    {"action": action, "issue": number, "text": text, "issue_object": context},
                    now=now,
                    sources=sources,
                )
            return self._answer(
                tool,
                "refused",
                "no_question",
                {
                    "action": action,
                    "issue": number,
                    "text": text,
                    "issue_object": context,
                    "question_waiting": _first_question(snapshot),
                },
                now=now,
                sources=sources,
            )
        if found.get("state") in _RUNNING_STATES:
            data = {"action": action, "issue": number, "text": text, "issue_object": context}
            return self._needs_yes(tool, data, snapshot, now, sources)
        return self._answer(
            tool,
            "refused",
            "not_running",
            {"action": action, "issue": number, "text": text, "issue_object": context, "running": running},
            now=now,
            sources=sources,
        )

    def _loop_data_for(self, snapshot: dict[str, Any], action: str) -> dict[str, Any]:
        """The loop fields for one loop answer."""
        return _loop_data(snapshot, action)

    def _loop_step_one(
        self, args: dict[str, Any], snapshot: dict[str, Any], now: datetime, sources: dict[str, Any]
    ) -> dict[str, Any]:
        """Start or stop the loop, step one: read back, or already there."""
        tool = "devorg_loop"
        action = args.get("action")
        if action not in _LOOP_ACTIONS:
            return self._answer(
                tool,
                "bad_input",
                "bad_input",
                {
                    **self._loop_data_for(snapshot, "start"),
                    "action": action if isinstance(action, str) else None,
                },
                now=now,
                sources=sources,
            )
        loop = snapshot.get("loop") or {}
        state = loop.get("state")
        if (action == "start" and state == "running") or (action == "stop" and state in ("stopped", "lost")):
            return self._answer(
                tool, "nothing", None, self._loop_data_for(snapshot, str(action)), now=now, sources=sources
            )
        return self._needs_yes(tool, self._loop_data_for(snapshot, str(action)), snapshot, now, sources)

    def _needs_yes(
        self,
        tool: str,
        data: dict[str, Any],
        snapshot: dict[str, Any],
        now: datetime,
        sources: dict[str, Any],
    ) -> dict[str, Any]:
        """Give the one open code for this question (VOICE-R16, R18)."""
        del snapshot
        opened, expires_in = self.codes.issue(
            tool=tool,
            action=str(data.get("action")),
            issue=data.get("issue") if isinstance(data.get("issue"), int) else None,
            text=data.get("text") if isinstance(data.get("text"), str) else None,
            now=now,
        )
        return self._answer(
            tool, "needs_yes", None, data, now=now, sources=sources, code=opened, expires_in=expires_in
        )

    # -- step two --------------------------------------------------------

    def _step_two(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Carry out the yes: re-read, refuse what no longer fits, else act."""
        snapshot, now = self.service.records()
        sources = _source_states(snapshot)
        code_value = args.get("code")
        code_text = code_value if isinstance(code_value, str) else None
        open_payload = self.codes.open_code
        payload_action = (
            open_payload.action if open_payload is not None and open_payload.tool == tool else None
        )

        def guess_action() -> str:
            if payload_action is not None:
                return payload_action
            return STEP1_ACTIONS.get(tool, "start")

        if not self.voice_marked:
            data: dict[str, Any] = {"action": guess_action()}
            if open_payload is not None and open_payload.tool == tool:
                data["issue"] = open_payload.issue
                data["text"] = open_payload.text
                found = _find(snapshot, open_payload.issue)
                if found is not None:
                    data["issue_object"] = _issue_context(found)
            data.update(
                {
                    key: value
                    for key, value in self._loop_data_for(snapshot, guess_action()).items()
                    if key not in data
                }
            )
            return self._answer(tool, "not_allowed", "not_voice", data, now=now, sources=sources)

        redeemed = self.codes.redeem(code_text, tool=tool, now=now)
        if redeemed.status == "used":
            return self._answer(
                tool,
                "nothing",
                "code_used",
                {"action": guess_action(), "issue": None},
                now=now,
                sources=sources,
            )
        if redeemed.status == "expired":
            return self._answer(
                tool, "refused", "code_expired", {"action": guess_action()}, now=now, sources=sources
            )
        if redeemed.status != "open" or redeemed.opened is None:
            return self._answer(
                tool, "refused", "code_unknown", {"action": guess_action()}, now=now, sources=sources
            )
        opened = redeemed.opened
        fresh, fresh_now = self.service.records()
        return self._carry_out(tool, opened, fresh, fresh_now)

    def _carry_out(
        self, tool: str, opened: OpenCode, snapshot: dict[str, Any], now: datetime
    ) -> dict[str, Any]:
        """Re-validate against fresh state, then apply and wait to see it."""
        sources = _source_states(snapshot)
        action = opened.action
        if tool in ("devorg_answer", "devorg_say"):
            found = _find(snapshot, opened.issue)
            context = _issue_context(found)
            base: dict[str, Any] = {
                "action": action,
                "issue": opened.issue,
                "text": opened.text,
                "issue_object": context or {"issue": opened.issue},
            }
            if action == "answer":
                needs = (
                    found.get("needs") if found is not None and isinstance(found.get("needs"), dict) else None
                )
                if found is None or needs is None or needs.get("kind") != "question":
                    base["state_after"] = (found or {}).get("state") or "gone"
                    return self._answer(tool, "refused", "changed", base, now=now, sources=sources)
            elif found is None or found.get("state") not in _RUNNING_STATES:
                base["state_after"] = (found or {}).get("state") or "gone"
                return self._answer(tool, "refused", "changed", base, now=now, sources=sources)
        else:
            loop = snapshot.get("loop") or {}
            state = loop.get("state")
            if (action == "start" and state == "running") or (
                action == "stop" and state in ("stopped", "lost")
            ):
                return self._answer(
                    tool, "nothing", None, self._loop_data_for(snapshot, action), now=now, sources=sources
                )

        event_name = self._event_name(opened, snapshot)
        event = self._event(opened, event_name, now)
        self.apply_effect(event=event, opened=opened, snapshot=snapshot, now=now)
        seen = self._wait_seen(event)
        after, after_now = self.service.records()
        data = self._step_two_data(opened, event_name, seen=seen, snapshot=after)
        outcome = "ok" if seen else "sent"
        reason = None if seen else "not_seen"
        return self._answer(tool, outcome, reason, data, now=after_now, sources=_source_states(after))

    def _event_name(self, opened: OpenCode, snapshot: dict[str, Any]) -> str:
        """The log event this yes writes."""
        if opened.action == "answer":
            return "operator.answered"
        if opened.action == "say":
            return "operator.said"
        if opened.action == "stop":
            return "loop.stopped"
        return "loop.resumed" if (snapshot.get("loop") or {}).get("state") == "paused" else "loop.started"

    def _event(self, opened: OpenCode, event_name: str, now: datetime) -> dict[str, Any]:
        """One log event, marked as made by voice (VOICE-R19)."""
        kinds = {
            "operator.answered": ("answered", "answered"),
            "operator.said": ("said", "said"),
            "loop.started": ("loop", "loop"),
            "loop.resumed": ("loop", "loop"),
            "loop.stopped": ("loop", "loop"),
        }
        kind, group = kinds[event_name]
        event: dict[str, Any] = {
            "at": _iso(now),
            "issue": opened.issue,
            "kind": kind,
            "group": group,
            "name": event_name,
            "via": "voice",
        }
        if opened.text is not None:
            event["text"] = opened.text
        return event

    def _step_two_data(
        self, opened: OpenCode, event_name: str, *, seen: bool, snapshot: dict[str, Any]
    ) -> dict[str, Any]:
        """The fields of a carried-out yes, read back after the act."""
        data: dict[str, Any] = {
            "action": opened.action,
            "event": event_name,
            "via": "voice",
            "issue": opened.issue,
            "text": opened.text,
            "seen": seen,
            "needs_you_count": _needs_count(snapshot),
        }
        if opened.action in ("answer", "say"):
            found = _find(snapshot, opened.issue)
            data["issue_object"] = _issue_context(found) or {"issue": opened.issue}
            data["state_after"] = (found or {}).get("state")
            data["first_need"] = _first_need(snapshot)
            data["is_pick"] = bool(_ready(snapshot)) and _ready(snapshot)[0].get("issue") == opened.issue
            data["issue_needs"] = bool(found is not None and isinstance(found.get("needs"), dict))
        else:
            data.update(self._loop_data_for(snapshot, opened.action))
            # The loop fields carry their own action; keep the event's.
            data["action"] = opened.action
        return data

    def _wait_seen(self, event: dict[str, Any]) -> bool:
        """Wait up to the limit for the effect to show in the log."""
        deadline = time.monotonic() + max(self.seen_timeout, 0.0)
        while True:
            snapshot, _now = self.service.records()
            for existing in snapshot.get("events") or []:
                if (
                    existing.get("name") == event.get("name")
                    and existing.get("issue") == event.get("issue")
                    and existing.get("via") == "voice"
                    and existing.get("at") == event.get("at")
                ):
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(self.poll_interval, max(deadline - time.monotonic(), 0.0)))

    # -- applying the effect ---------------------------------------------

    def apply_effect(
        self, *, event: dict[str, Any], opened: OpenCode, snapshot: dict[str, Any], now: datetime
    ) -> None:
        """Write the yes into the records: the log, and the state it changes.

        The log event is marked ``via: voice``. An answer clears the
        question and leaves the issue ready; the loop's file says the
        new loop state. The same changes are kept as an overlay, so a
        variant laying its own loop or issue over the base records
        cannot undo them on the next read.
        """
        fixture_dir = self.service.fixture_dir
        log_path = fixture_dir / "log.json"
        log_data: dict[str, Any] = {"events": []}
        if log_path.exists():
            loaded = json.loads(log_path.read_text())
            if isinstance(loaded, dict) and isinstance(loaded.get("events"), list):
                log_data = loaded
        log_data["events"] = [*log_data["events"], event]
        log_path.write_text(json.dumps(log_data, indent=2) + "\n")

        overlay: dict[str, Any] = {"issues": {}, "loop": None}
        if opened.action == "answer" and opened.issue is not None:
            patch: dict[str, Any] = {"state": "ready", "needs": None, "since": _iso(now)}
            self._patch_issue_file(fixture_dir, opened.issue, patch)
            overlay["issues"][str(opened.issue)] = patch
        if opened.action in ("start", "stop"):
            loop = snapshot.get("loop") or {}
            new_loop = copy.deepcopy(loop)
            new_loop.update(
                {
                    "state": "running" if opened.action == "start" else "stopped",
                    "since": _iso(now),
                    "at": _iso(now),
                    "needs_operator": False,
                    "needs_asks": None,
                    "cause_spoken": None,
                    "cause_detail": None,
                }
            )
            loop_path = fixture_dir / "loop.json"
            if loop_path.exists():
                loaded_loop = json.loads(loop_path.read_text())
                base_loop = loaded_loop if isinstance(loaded_loop, dict) else {}
            else:
                base_loop = {}
            base_loop.update(new_loop)
            loop_path.write_text(json.dumps(base_loop, indent=2) + "\n")
            overlay["loop"] = new_loop
        if overlay["issues"] or overlay["loop"] is not None:
            self.service.apply_steer_overlay(overlay)

    def _patch_issue_file(self, fixture_dir: Path, number: int, patch: dict[str, Any]) -> None:
        """Lay the same patch a yes makes onto the board file itself."""
        board_path = fixture_dir / "board.json"
        if not board_path.exists():
            return
        loaded = json.loads(board_path.read_text())
        if not isinstance(loaded, dict):
            return
        for issue in loaded.get("issues") or []:
            if isinstance(issue, dict) and issue.get("issue") == number:
                issue.update(copy.deepcopy(patch))
                labels = issue.get("labels")
                if isinstance(labels, list):
                    issue["labels"] = [label for label in labels if label != "needs:human"]
        board_path.write_text(json.dumps(loaded, indent=2) + "\n")


__all__ = ["MAX_TEXT_LENGTH", "SEEN_TIMEOUT_SECONDS", "SteerService", "TokenValid"]
