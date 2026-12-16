"""The hub checks a delivery needs, decided once for doctor and the loop (DEL-R33).

``dev-org doctor`` shows these checks as rows; the loop makes the same
checks before every attempt and refuses the attempt on the first one
missing. Both read the same :class:`HubFacts` through the same functions
here, so the two can never disagree on what is missing or how it is said.

The checks are decided from facts alone: no network, no engine session and
no call to the model. Gathering the facts (reading the keys file, the
project settings) is the caller's job, so the core knows only what a hub
must offer, never where a setting is kept.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Check:
    """One check's result: its name, its state and what was found.

    ``state`` is ``ok``, ``note`` or ``MISSING``. ``fix`` is the way to fix
    it, ending ``then:`` when a command follows; ``command`` is that
    command, shown alone and never wrapped (CLI-R13).
    """

    name: str
    state: str
    found: str
    fix: str | None = None
    command: str | None = None


@dataclass(frozen=True)
class HubFacts:
    """What the hub holds, as read by the caller; never a credential's value.

    ``key_name`` and ``key_reason`` describe the engine platform key the
    model's provider needs: the name, and why it is unusable (``None`` when
    it is usable or when the model names no provider).
    """

    git_installed: bool
    app_id_set: bool
    pem_present: bool
    keys_file: str
    pem_file: str
    model: str
    key_name: str | None
    key_reason: str | None
    checks_command: str
    settings_file: str


def check_git(facts: HubFacts) -> Check:
    """git: installed, the one tool every delivery runs through."""
    if facts.git_installed:
        return Check("git", "ok", "installed")
    return Check("git", "MISSING", "git is not installed", fix="install git for your system")


def check_identity(facts: HubFacts) -> Check:
    """dev-org's own GitHub identity: its id and key, in their places."""
    if facts.app_id_set and facts.pem_present:
        return Check("identity", "ok", "dev-org's own GitHub identity: id and key in place")
    missing: list[str] = []
    if not facts.app_id_set:
        missing.append(f"GITHUB_APP_ID is missing from {facts.keys_file}")
    if not facts.pem_present:
        missing.append(f"the key file is missing: {facts.pem_file}")
    fix = "give dev-org its id and key in the config folder"
    return Check("identity", "MISSING", "; ".join(missing), fix=fix)


def check_model(facts: HubFacts) -> Check:
    """The model: set, and the engine platform key its provider needs (ADR-DEV-025)."""
    if not facts.model:
        fix = f"set [project] model in {facts.settings_file}"
        return Check("model", "MISSING", "no model is set", fix=fix)
    if facts.key_name is not None and facts.key_reason is not None:
        hint = facts.key_name.removesuffix("_API_KEY").lower()
        return Check(
            "model",
            "MISSING",
            f"{facts.model}: {facts.key_reason}",
            fix=f"add {facts.key_name}=<sk-{hint}-...> to it",
        )
    return Check("model", "ok", f"{facts.model} is set, and the engine uses it")


def check_checks(facts: HubFacts) -> Check:
    """The project's check command: set, so a delivery can run it."""
    if facts.checks_command.strip():
        return Check("checks", "ok", "the project's check command is set")
    return Check(
        "checks",
        "MISSING",
        "the project's check command is not set",
        fix=f"set it in {facts.settings_file}",
    )


def delivery_checks(facts: HubFacts) -> tuple[Check, ...]:
    """Every check a delivery needs that the facts decide, in DEL-E2 order."""
    return (check_git(facts), check_identity(facts), check_model(facts), check_checks(facts))


def first_missing(facts: HubFacts) -> Check | None:
    """The first check a delivery needs that is missing, or ``None`` when all hold."""
    return next((check for check in delivery_checks(facts) if check.state == "MISSING"), None)


def refusal_reason(check: Check) -> str:
    """The words a refusal uses for a missing check: its name and what was found."""
    return f"{check.name}: {check.found}"


#: A real start's past-tense verdicts, and how a dry run says them (DEL-R34).
_DRY_RUN_WORDS = (("was refused", "would be refused"), ("was not delivered", "would not be delivered"))


def as_dry_run(verdict: str) -> str:
    """A real start's verdict, framed as what a dry run would see (DEL-R34).

    The reason stays word for word; only the verb changes, so a dry run and
    the start that follows it can be compared line by line.
    """
    for real, dry in _DRY_RUN_WORDS:
        verdict = verdict.replace(real, dry)
    return verdict
