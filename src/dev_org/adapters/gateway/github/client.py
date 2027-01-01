"""The GitHub client: how dev-org reaches GitHub, with no board or pull request logic.

Holds the GitHub App credentials and the calls every GitHub operation is made
of: the JWT and the short-lived installation token (section 10.3), REST and
GraphQL requests, and the ``git`` and ``gh`` commands. ``GitHubAdapter``
inherits it and builds the board, pull request and conflict operations on top.
The token stays in the gateway; it is never sent to the agent process.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

import jwt

from dev_org.adapters.gateway.github.cut_short import cut_short_message, tries_for
from dev_org.adapters.gateway.github.import_join import join_python_imports
from dev_org.adapters.gateway.github.mend_side import keep_mend_sides
from dev_org.foundation.support import gh_token
from dev_org.model.names.branches import (
    is_folder_guide,
    is_module_file,
    merge_guide_edits,
    merge_json_maps,
    merge_module_lists,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: GitHub's REST API returns dynamically shaped JSON; internally we treat it
#: as Any and shape it into the contract's dict[str, object] at the edge.
JSON = dict[str, Any]

#: The most rows GitHub gives in one page of a list.
PAGE_ROWS = 100

#: How many rebase steps a conflict repair walks before it gives up.
_REBASE_STEP_LIMIT = 500


def _git_in(folder: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run one git command in a checkout and return the finished process."""
    git = shutil.which("git")
    if git is None:
        msg = "git is not installed"
        raise RuntimeError(msg)
    env = {**os.environ, "GIT_EDITOR": "true"}
    return subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", folder, *args],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env=env,
    )


def rebase_taking_main(
    folder: str,
    generated: frozenset[str],
    base: str = "origin/main",
    merged: frozenset[str] = frozenset(),
    mend: MendSide | None = None,
) -> set[str]:
    """Rebase the checked-out branch onto ``base``, taking main's generated files.

    Each step that stops on a conflict is resolved only when every conflicted
    path is in ``generated`` or ``merged``: a generated path takes the side
    already on ``base`` (the script rewrites it afterwards), and a merged path
    is a JSON map joined key by key with main's values winning (issue #3639).
    With ``mend``, a hand-written path that only mend commits changed on main
    keeps main's side of its hunks, named in ``mend.kept`` (issue #4243).
    Two hand-written kinds of file are resolved here too. A folder guide
    (``**/AGENTS.md``, issue #4249) gets both sides' edits when they changed
    separate base lines, or only appended words to the same one (issue #5149).
    A ``module.toml`` whose sides only added entries to its ``tests`` list gets
    one list holding both (issue #5149). A Python file whose every clash is
    new imports on both sides gets both sides' imports, sorted (issue #5450).
    A stop in any other path, a merged
    file that is not a JSON map, or any other clash in those two kinds aborts
    the rebase and raises (t-GH-868). Returns the
    generated paths a step took from main.
    """
    since = f"{_git_in(folder, 'merge-base', 'HEAD', base).stdout.strip()}..{base}"
    if _git_in(folder, "rebase", base).returncode == 0:
        return set()
    allowed = generated | merged
    taken: set[str] = set()
    for _step in range(_REBASE_STEP_LIMIT):
        conflicted = _conflicted_paths(folder)
        merged_paths = conflicted & merged
        gen_paths = conflicted & generated
        guides = {path for path in conflicted if is_folder_guide(path)}
        modules = {path for path in conflicted if is_module_file(path)}
        hand = conflicted - allowed - guides - modules
        hand -= join_python_imports(_git_in, folder, hand)
        if not conflicted or not _kept_mend_side(folder, hand, since, mend):
            _abort_rebase(folder, conflicted, allowed)
        _merge_maps(folder, merged_paths)
        _merge_guides(folder, guides)
        _merge_guides(folder, modules, merge_module_lists)
        taken |= gen_paths
        if _take_main_side(folder, gen_paths):
            return taken
    _git_in(folder, "rebase", "--abort")
    msg = "the rebase did not finish within its step limit"
    raise RuntimeError(msg)


@dataclass
class MendSide:
    """How a rebase tells a mend's lines on main, and the hunks it kept from them (issue #4243)."""

    is_mend: Callable[[str], bool]
    kept: list[str] = field(default_factory=list)


def _kept_mend_side(folder: str, hand: set[str], since: str, mend: MendSide | None) -> bool:
    """True when no hand-written path conflicts, or each one took a mend's side from main."""
    if not hand:
        return True
    if mend is None:
        return False
    hunks = keep_mend_sides(_git_in, folder, hand, since, mend.is_mend)
    if hunks is None:
        return False
    mend.kept.extend(hunks)
    return True


def _merge_maps(folder: str, paths: set[str]) -> None:
    """Join each conflicted JSON map key by key, main's value winning; abort on a broken side."""
    for path in sorted(paths):
        main_side = _git_in(folder, "show", f":2:{path}").stdout
        branch_side = _git_in(folder, "show", f":3:{path}").stdout
        try:
            joined = merge_json_maps(main_side, branch_side)
        except (ValueError, TypeError) as error:
            _git_in(folder, "rebase", "--abort")
            msg = f"cannot join {path} key by key: {error}"
            raise RuntimeError(msg) from error
        (Path(folder) / path).write_text(joined, encoding="utf-8")
        _git_in(folder, "add", "--", path)


def _merge_guides(
    folder: str, paths: set[str], merge: Callable[[str, str, str], str | None] = merge_guide_edits
) -> None:
    """Resolve each folder guide by writing both sides' edits; abort on an overlapping base line.

    ``merge`` joins a file's main, branch and base sides; a ``module.toml``
    passes the test-list join (issue #5149).

    A guide's two sides changed files listed next to each other, so git calls
    their neighbouring edits one conflict even though no base line changed on
    both sides (issue #4249). Writing both sides' changes is the obvious right
    answer; an overlapping base line still needs judgement and aborts the rebase
    like any other hand-written conflict (t-GH-868).
    """
    for path in sorted(paths):
        base_side = _git_in(folder, "show", f":1:{path}").stdout
        main_side = _git_in(folder, "show", f":2:{path}").stdout
        branch_side = _git_in(folder, "show", f":3:{path}").stdout
        merged = merge(main_side, branch_side, base_side)
        if merged is None:
            _abort_rebase(folder, {path}, frozenset())
        (Path(folder) / path).write_text(merged, encoding="utf-8")
        _git_in(folder, "add", "--", path)


def _conflicted_paths(folder: str) -> set[str]:
    """The paths the stopped rebase step left unmerged."""
    listed = _git_in(folder, "diff", "--name-only", "--diff-filter=U")
    return {line.strip() for line in listed.stdout.splitlines() if line.strip()}


def _abort_rebase(folder: str, conflicted: set[str], generated: frozenset[str]) -> NoReturn:
    """Abort the rebase and raise, naming the hand-written files that conflicted."""
    _git_in(folder, "rebase", "--abort")
    hand = ", ".join(sorted(conflicted - generated)) or "an unreadable step"
    msg = f"the rebase stopped in a file no script writes: {hand}"
    raise RuntimeError(msg)


def _take_main_side(folder: str, conflicted: set[str]) -> bool:
    """Resolve one step with the base's side of each path; True when the rebase finished."""
    for path in sorted(conflicted):
        _git_in(folder, "checkout", "--ours", "--", path)
        _git_in(folder, "add", "--", path)
    nothing_left = _git_in(folder, "diff", "--cached", "--quiet").returncode == 0
    done = _git_in(folder, "rebase", "--skip" if nothing_left else "--continue")
    return done.returncode == 0


#: The user and secret part of a URL, as in ``https://user:secret@host``.
_URL_CREDENTIALS = re.compile(r"(?<=://)[^/@\s]+@")


def _without_credentials(text: str) -> str:
    """``text`` with any user and secret in a URL replaced, so an error never carries them."""
    return _URL_CREDENTIALS.sub("***@", text)


#: The environment's tokens, which belong to the operator and never reach dev-org's gh.
_OPERATOR_TOKENS = frozenset({"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"})


class NoAppTokenError(RuntimeError):
    """A gh call refused because the GitHub App gave no token (BOX-R2)."""

    def __init__(self, cause: str) -> None:
        """Name the refusal and its cause, so the reader knows the operator was not used."""
        super().__init__(f"no GitHub App token, so dev-org does not act on GitHub: {cause}")


class GitHubClient:
    """The credentials and the raw calls of the dev-org-app installation."""

    def __init__(
        self,
        *,
        app_id: int,
        private_key_path: str | Path,
        repo: str,
        host: str = "api.github.com",
        gh_runner: Callable[[Sequence[str], Mapping[str, str]], tuple[int, str, str]] | None = None,
    ) -> None:
        """Bind the client to the app credentials and the target repository.

        The private key is read lazily on first use, so constructing the
        client does not require the file to exist yet. ``gh_runner`` is an
        injectable ``gh`` command runner for tests; production uses the real
        ``gh`` binary with an installation token.
        """
        self.app_id = app_id
        self.private_key_path = Path(private_key_path)
        self._private_key: str | None = None
        self.repo = repo
        self.host = host
        self._gh_runner = gh_runner

    def _key(self) -> str:
        """Read the private key once and cache it."""
        if self._private_key is None:
            self._private_key = self.private_key_path.read_text()
        return self._private_key

    # -- auth --------------------------------------------------------------

    def make_jwt(self) -> str:
        """A short-lived JWT signed with the app's private key.

        Public so tests and diagnostics can inspect the token format without
        triggering an installation-token exchange.
        """
        return gh_token.make_jwt(self.app_id, self._key())

    def installation_token(self) -> str:
        """Exchange the JWT for a short-lived installation access token.

        Public for the loop's own ``gh`` calls (issue #1335). The exchange is
        ``gh_token.mint``'s, sent through this client's own REST calls (issue #5480).
        """
        return gh_token.mint(
            self.repo,
            make=self.make_jwt,
            call=lambda method, path, token: self._api_authed(method, path, token=token),
        )

    # -- REST and GraphQL ----------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        body: JSON | None = None,
        accept: str = "application/vnd.github+json",
    ) -> urllib.request.Request:
        url = f"https://{self.host}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        for key, value in headers.items():
            req.add_header(key, value)
        return req

    def _api_authed(self, method: str, path: str, *, token: str, body: JSON | None = None) -> JSON:
        """Call the GitHub API with an explicit bearer token (JWT or install)."""
        req = self._request(method, path, headers={"Authorization": f"Bearer {token}"}, body=body)
        return self._call(req)

    def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON:
        """Call the GitHub API with an installation token."""
        token = self.installation_token()
        return self._api_authed(method, path, token=token, body=body)

    def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]:
        """Call the GitHub API and require the result to be a JSON list."""
        token = self.installation_token()
        req = self._request(method, path, headers={"Authorization": f"Bearer {token}"}, body=body)
        result = self._call_raw(req)
        if not isinstance(result, list):
            msg = f"expected a JSON list from {path}, got {type(result).__name__}"
            raise TypeError(msg)
        return result

    def _api_pages(self, path: str) -> list[JSON]:
        """Every row of a GitHub list, read page by page.

        GitHub answers 30 rows unless asked for more, and never over 100. A
        reader that stops at the first page takes the rest for missing: on 25
        December the open lesson #4171 was filed again as #4382 (issue #4481).
        """
        joiner = "&" if "?" in path else "?"
        rows: list[JSON] = []
        for page in count(1):
            answer = self._api_list("GET", f"{path}{joiner}per_page={PAGE_ROWS}&page={page}")
            rows += answer
            if len(answer) < PAGE_ROWS:
                break
        return rows

    def _call_raw(self, req: urllib.request.Request) -> Any:
        """Perform the HTTP call and return the decoded JSON of any shape.

        An answer GitHub cuts short is read again when the call only reads,
        and raised as a ``RuntimeError`` naming the call when it stays short,
        so the callers' guards catch it (issue #4935).
        """
        tries = tries_for(req)
        for _ in range(tries - 1):
            with contextlib.suppress(http.client.IncompleteRead):
                return self._call_once(req)
        try:
            return self._call_once(req)
        except http.client.IncompleteRead as exc:
            raise RuntimeError(cut_short_message(req, tries)) from exc

    @staticmethod
    def _call_once(req: urllib.request.Request) -> Any:
        """Send the call once and decode its JSON answer."""
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - host is fixed to api.github.com
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            msg = f"github api {req.get_method()} {req.full_url} -> {exc.code}: {body[:200]}"
            raise RuntimeError(msg) from exc

    def _call(self, req: urllib.request.Request) -> JSON:
        """Perform the HTTP call and require a JSON object result."""
        parsed = self._call_raw(req)
        if not isinstance(parsed, dict):
            msg = f"expected a JSON object from {req.full_url}, got {type(parsed).__name__}"
            raise TypeError(msg)
        return parsed

    def _graphql(self, query: str, variables: dict[str, object] | None = None) -> JSON:
        """POST one GraphQL query as the installation.

        GitHub Projects v2 has no REST surface, so the board is read and
        written here. A GraphQL answer with ``errors`` is a concrete
        failure, never a silently empty board.
        """
        token = self.installation_token()
        req = self._request(
            "POST",
            "/graphql",
            headers={"Authorization": f"Bearer {token}"},
            body={"query": query, "variables": variables or {}},
        )
        answer = self._call(req)
        if answer.get("errors"):
            msg = f"github graphql: {answer['errors']}"
            raise RuntimeError(msg)
        data = answer.get("data")
        return data if isinstance(data, dict) else {}

    # -- git and gh ------------------------------------------------------------

    def _authed_remote(self) -> str:
        """The repository's remote URL carrying dev-org's installation identity.

        A plain https URL gains the ``x-access-token`` part dev-org's app token
        authenticates with; a local path or ssh URL (a test's local bare origin)
        is used as it is, because the installation token is only for https.
        """
        if self.repo.startswith("/") or self.repo.startswith("file:") or self.repo.startswith("ssh"):
            return self.repo
        token = self.installation_token()
        return f"https://x-access-token:{token}@github.com/{self.repo}.git"

    @staticmethod
    def _run_git_in(folder: str, *args: str) -> None:
        """Run one git command inside a checked-out clone, on failure raise."""
        GitHubClient._run_git("--git-dir", str(Path(folder) / ".git"), "-C", folder, *args)

    @staticmethod
    def _run_git(*args: str) -> None:
        """Run one git command against a clone, on failure raise the message."""
        git = shutil.which("git")
        if git is None:
            msg = "git is not installed"
            raise RuntimeError(msg)
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, *args],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if done.returncode != 0:
            msg = f"git {' '.join(args)} failed: {done.stderr.strip()[-300:]}"
            raise RuntimeError(_without_credentials(msg))

    @staticmethod
    def _run_shell_in(folder: str, command: str) -> None:
        """Run one regenerating command inside the clone, on failure raise."""
        done = subprocess.run(  # noqa: S602 - the caller's own regenerating command
            command,
            shell=True,
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if done.returncode != 0:
            msg = f"the regenerating command failed: {done.stderr.strip()[-300:]}"
            raise RuntimeError(msg)

    @staticmethod
    def _git_dirty_in(folder: str) -> bool:
        """Whether the clone's working tree has changes after regeneration."""
        git = shutil.which("git")
        if git is None:
            return False
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", folder, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return bool(done.returncode == 0 and done.stdout.strip())

    def _gh_token(self) -> str:
        """The app's installation token for one gh call, or a refusal that names why.

        A token in the environment, or gh's own login, is the operator's, so
        it never stands in for the app's (BOX-R2, DEL-R26).
        """
        try:
            token = self.installation_token()
        except (OSError, RuntimeError, TypeError, ValueError, KeyError, jwt.PyJWTError) as error:
            raise NoAppTokenError(str(error)) from error
        if not token:
            msg = "GitHub gave an empty token"
            raise NoAppTokenError(msg)
        return token

    def _run_gh(self, args: Sequence[str]) -> str:
        """Run one gh command as the app; return stdout or raise.

        The command always carries the app's short-lived installation token;
        without one it is refused with ``NoAppTokenError`` and never runs.
        """
        gh = shutil.which("gh")
        if gh is None:
            msg = "gh is not installed"
            raise RuntimeError(msg)
        env = {key: value for key, value in os.environ.items() if key not in _OPERATOR_TOKENS}
        env["GH_TOKEN"] = self._gh_token()
        if self._gh_runner is not None:
            returncode, stdout, stderr = self._gh_runner([gh, *args], env)
        else:
            done = subprocess.run(  # noqa: S603 - gh with our own arguments
                [gh, *args],
                capture_output=True,
                text=True,
                env=env,
                timeout=120,
                check=False,
            )
            returncode, stdout, stderr = done.returncode, done.stdout, done.stderr
        if returncode != 0:
            msg = f"gh {' '.join(args)} failed: {stderr.strip()[-300:]}"
            raise RuntimeError(msg)
        return stdout
