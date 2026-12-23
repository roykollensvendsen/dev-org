"""Read the hub's facts for the shared hub checks, and refuse an attempt on one missing.

:mod:`dev_org.core.hub_checks` decides what is missing; this module reads
where each fact is kept (the keys file, the project settings, the path)
so ``doctor``, ``start`` and the delivery entry all hand the core the same
facts (DEL-R33).
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.core import hub_checks
from dev_org.core.delivery_error import DeliveryRefusedError

if TYPE_CHECKING:
    from collections.abc import Callable


def read() -> hub_checks.HubFacts:
    """The hub's facts as the settings hold them today."""
    model = settings.engine_model() or ""
    key = settings.resolve_engine_key(model) if model else None
    project = settings.project_settings()
    command = project.get("checks") or project.get("check_command")
    return hub_checks.HubFacts(
        git_installed=shutil.which("git") is not None,
        app_id_set=bool(settings.read_key("GITHUB_APP_ID")),
        pem_present=settings.PEM_FILE.exists(),
        keys_file=str(settings.KEYS_FILE),
        pem_file=str(settings.PEM_FILE),
        model=model,
        key_name=key.name if key is not None else None,
        key_reason=key.reason if key is not None else None,
        checks_command=command if isinstance(command, str) else "",
        settings_file=str(settings.PROJECT_SETTINGS_FILE),
    )


def _facts_for_an_attempt(facts: hub_checks.HubFacts, *, needs_model: bool) -> hub_checks.HubFacts:
    """The facts with what the engine or the project brings itself filled in."""
    if not needs_model:
        facts = replace(facts, model=facts.model or "the engine's own", key_name=None, key_reason=None)
    # The delivery reads its check command from the project when the hub
    # names none, so a missing one is doctor's note, not an attempt's refusal.
    return replace(facts, checks_command=facts.checks_command or "the project's own")


def _fix_in_words(missing: hub_checks.Check) -> str:
    """The way to fix a missing check, on one line, with its command when it has one."""
    return " ".join(part for part in (missing.fix, missing.command) if part) or "run dev-org doctor"


def _refused_record(external_id: str, reason: str, fix: str) -> dict[str, object]:
    """The ``delivery.refused`` record of an attempt that never started."""
    number = str(external_id or "").removeprefix("GH-")
    return {
        "event_type": "delivery.refused",
        "task_id": f"t-GH-{number}" if number else "",
        "title": external_id,
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"reason": reason, "detail": fix},
    }


def refused_attempt(
    external_id: str,
    journal: Callable[[dict[str, object]], None],
    facts: hub_checks.HubFacts | None = None,
    *,
    needs_model: bool = True,
) -> DeliveryRefusedError | None:
    """The refusal of an attempt on a hub that lacks something, or ``None``.

    On a missing check this writes ``delivery.refused`` through ``journal``
    with the missing thing as its reason, before any engine session starts,
    and returns the refusal for the caller to raise. ``needs_model`` is
    false for an engine that owns its model (Claude Code, A51).
    """
    found = facts if facts is not None else read()
    missing = hub_checks.first_missing(_facts_for_an_attempt(found, needs_model=needs_model))
    if missing is None:
        return None
    reason = hub_checks.refusal_reason(missing)
    fix = _fix_in_words(missing)
    journal(_refused_record(external_id, reason, fix))
    return DeliveryRefusedError(
        error=f"{external_id} was not delivered: the hub lacks {missing.name}",
        why=reason,
        next=fix,
        external_id=external_id,
    )
