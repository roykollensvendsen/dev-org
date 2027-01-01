"""What runs inside a rented machine to deliver one issue (issue #349, ADR-DEV-024).

Two small programs are sent into the machine as files. The room script runs
as root: it makes an unprivileged user, starts the proxy, and runs the engine
as that user on a clone of the sent bundle. The proxy holds the model key,
which the engine's user cannot read, and adds it to each request it passes on
to the model's host. The key is only ever named here by its path.

A guard that the engine's Python programs load refuses a run of the whole test
suite there, because dev-org runs it after the engine stops (issue #2995).
"""

from __future__ import annotations

from dev_org.adapters.agents.test_scope import AFFECTED_TESTS_RULE

#: Where each sent and returned file sits, below the machine's root home.
KEY_FILE = "model.key"
PROXY_FILE = "proxy.py"
ROOM_FILE = "room.sh"
MANDATE_FILE = "mandate.md"
REPORT_FILE = "report.json"
#: The commit message for changes the engine had not committed; the file names are added there.
LEFTOVER_FILE = "leftover.md"

#: The exit code ``timeout`` gives a program whose time ran out.
OUT_OF_TIME = 124

#: How the room script begins its last line when the machine has no Internet.
NO_INTERNET = "setup stopped: no Internet on this machine"

#: What the engine's brief says on a rented machine, where only one folder's work comes back.
#: A repository's own guide may ask for a separate working copy, so the brief says why not here.
WORK_HERE_RULE = (
    "Do all work in the folder you were started in, and commit it there. That folder is already a "
    "separate working copy made for this delivery. Never make or use another one (no `git worktree "
    "add`, no second clone), even where the repository's own guide asks for it: this machine is "
    "deleted afterwards, and only the work in the given folder is brought back."
)

PROXY_SCRIPT = '''"""Pass model requests on with the key added; only root can read the key."""
import http.server, os, sys, urllib.error, urllib.request

KEY = open(sys.argv[1]).read().strip()
os.unlink(sys.argv[1])
UPSTREAM = sys.argv[2].rstrip("/")


class Proxy(http.server.BaseHTTPRequestHandler):
    def _pass(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
        request = urllib.request.Request(UPSTREAM + self.path, data=body, method=self.command)
        request.add_header("Authorization", "Bearer " + KEY)
        request.add_header("Content-Type", self.headers.get("Content-Type", "application/json"))
        request.add_header("User-Agent", "dev-org")
        try:
            answer = urllib.request.urlopen(request, timeout=600)
        except urllib.error.HTTPError as error:
            answer = error
        self.send_response(answer.status)
        self.send_header("Content-Type", answer.headers.get("Content-Type", "application/json"))
        self.send_header("Connection", "close")
        self.end_headers()
        while chunk := answer.read1(65536):
            self.wfile.write(chunk)
            self.wfile.flush()

    do_GET = do_POST = _pass

    def log_message(self, *args):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", 8377), Proxy).serve_forever()
'''

#: Python loads a file named ``sitecustomize`` before any program, so this sees every test run,
#: whether it starts through ``uv run``, ``python -m`` or the environment's own script.
_GUARD_RULE = f'''"""Refuse a run of the whole test suite; dev-org runs it after the engine stops."""
RULE = {AFFECTED_TESTS_RULE!r}
'''
_GUARD_CHECK = '''
import os, sys

# Options whose next word is their value, never a test to run.
VALUED = {"-c", "-k", "-m", "-o", "-p", "-W", "--basetemp", "--confcutdir", "--cov", "--cov-config"}
VALUED |= {"--deselect", "--ignore", "--ignore-glob", "--junitxml", "--rootdir"}
QUESTIONS = {"-h", "--help", "-V", "--version"}


def program(words):
    """The name of the program Python was asked to run, and its arguments."""
    words = iter(words)
    for word in words:
        if word == "-m":
            return next(words, ""), list(words)
        if word in ("-W", "-X"):
            next(words, None)
        elif word == "-c" or not word.startswith("-"):
            return os.path.basename(word), list(words)
    return "", []


def tests_named(arguments):
    """The test files and folders among pytest's arguments, from the current folder."""
    words = iter(arguments)
    for word in words:
        if word in VALUED:
            next(words, None)
        elif not word.startswith("-"):
            path = word.split("::")[0]
            if path.endswith(".py") or os.path.isdir(path):
                yield os.path.relpath(path)


def runs_everything(name, arguments):
    if QUESTIONS.intersection(arguments):
        return False
    if name in ("dev-org", "dev_org"):
        return arguments[:1] == ["check"]
    if name not in ("pytest", "py.test"):
        return False
    named = set(tests_named(arguments))
    return not named or bool(named & {".", "tests"})


name, arguments = program(sys.orig_argv[1:])
# A test that was let through may start such a run itself, on a small project of its own.
if "DEV_ORG_TESTS_NAMED" not in os.environ:
    if runs_everything(name, arguments):
        print("refused:", RULE, file=sys.stderr, flush=True)
        os._exit(2)
    if name in ("pytest", "py.test"):
        os.environ["DEV_ORG_TESTS_NAMED"] = "1"
'''

#: Arguments: the model, its provider, the provider's address, the engine's seconds.
ROOM_SCRIPT = (
    """#!/bin/bash
set -euo pipefail
model=$1 provider=$2 upstream=$3 seconds=$4
cd /root
chmod 700 /root
chmod 600 model.key
# Stop unless the machine can look up and reach the host $1. A machine that has just started may
# need a moment, so it is asked three times. Nothing is installed yet, so curl may be missing.
need_internet() {
    local host=$1 try lacks
    for try in 1 2 3; do
        if ! timeout 10 getent ahosts "$host" >/dev/null 2>&1; then
            lacks="look up $host"
        elif ! timeout 10 bash -c 'exec 3<>"/dev/tcp/$0/443"' "$host" >/dev/null 2>&1; then
            lacks="reach $host"
        else
            return 0
        fi
        [ "$try" -eq 3 ] || sleep 5
    done
    echo "setup stopped: no Internet on this machine: it cannot $lacks"
    exit 1
}
need_internet opencode.ai
command -v git >/dev/null && command -v curl >/dev/null || {
    apt-get update -qq && apt-get install -y -qq git curl python3 ca-certificates
}
id agent >/dev/null 2>&1 || useradd -m -s /bin/bash agent
home=/home/agent
tools=$home/.opencode/bin:$home/.local/bin:/usr/bin:/bin
as_agent() { runuser -u agent -- env -i HOME=$home PATH=$tools "$@"; }
# The last lines an installer wrote, without colours, blank lines and progress bars.
last_lines() {
    tr '\\r' '\\n' <"$1" | sed -e 's/\\x1b\\[[0-9;]*m//g' -e '/^[-#=O .0-9%[:space:]]*$/d' |
        tail -n 10 | tail -c 1000
}
# Install the program $1 with the script at $2, run by the shell $3. A program that does not
# answer afterwards is installed once more; then the setup stops and says why.
install_program() {
    local said=install-$1.log try installed answered
    for try in 1 2; do
        installed=0 answered=0
        as_agent bash -o pipefail -c 'cd && curl -fsSL "$1" | "$2"' install "$2" "$3" \\
            </dev/null >"$said" 2>&1 || installed=$?
        as_agent bash -c 'cd && "$1" --version' check "$1" </dev/null >>"$said" 2>&1 || answered=$?
        [ "$answered" -ne 0 ] || return 0
        [ "$try" -eq 2 ] || sleep 5
    done
    echo "setup stopped: $1 does not answer --version after two installs" \\
        "(installer exit $installed, --version exit $answered). The installer's last lines:"
    last_lines "$said"
    exit 1
}
install_program opencode https://opencode.ai/install bash
install_program uv https://astral.sh/uv/install.sh sh
setsid python3 proxy.py model.key "$upstream" </dev/null >/dev/null 2>&1 &
proxy=$!
trap 'kill $proxy 2>/dev/null || true' EXIT
install -o agent -m 600 in.bundle mandate.md $home/
as_agent git clone --quiet $home/in.bundle $home/work
sent=$(as_agent git -C $home/work rev-parse HEAD)
as_agent git -C $home/work config user.name dev-org
as_agent git -C $home/work config user.email dev-org@localhost
options='{"baseURL":"http://127.0.0.1:8377","apiKey":"held-by-the-proxy"}'
printf '{"provider":{"%s":{"options":%s}},"permission":"allow"}' "$provider" "$options" >/tmp/opencode.json
chmod 644 /tmp/opencode.json
guard=$home/.dev-org-guard
as_agent bash -c 'mkdir -p "$1" && cat >"$1/sitecustomize.py"' guard "$guard" <<'END_OF_GUARD'
"""
    + _GUARD_RULE
    + _GUARD_CHECK
    + """END_OF_GUARD
# An engine that fails or runs out of time still has work worth keeping, so the script goes on.
ended=0
as_agent PYTHONPATH="$guard" OPENCODE_CONFIG=/tmp/opencode.json timeout "$seconds" bash -c \\
    'cd ~/work && exec opencode run --model "$1" "$(cat ~/mandate.md)" </dev/null' engine "$model" ||
    ended=$?
work_git() { as_agent git -C $home/work -c core.hooksPath=/dev/null "$@"; }
# The other working copies that hold the sent commit, in every folder the engine's user can write,
# and any repository made inside the given folder, unless the sent one ignores its place.
shared="/tmp /var/tmp /dev/shm"
other_copies() {
    local found
    as_agent bash -c 'cd && exec timeout 60 find "$@" -name .git' find $home $shared </dev/null 2>/dev/null |
        while IFS= read -r found; do
            [ "$found" != "$home/work/.git" ] || continue
            found=${found%/.git}
            if as_agent git --git-dir="$found/.git" cat-file -e "$sent" </dev/null 2>/dev/null; then
                echo "$found"
            elif [ "$found" != "${found#$home/work/}" ]; then
                work_git check-ignore -q "$found" </dev/null || echo "$found"
            fi
        done
}
# Name the working copies in $1 in the report, also when the engine wrote none that can be read.
report_copies() {
    python3 -I -c '
import json, sys
try:
    report = json.load(open("report.json"))
except ValueError:
    report = {}
report = report if isinstance(report, dict) else {}
report.setdefault("schema", "dev-org.engine-report.v1")
said = report.get("weak_points") or []
report["weak_points"] = (said if isinstance(said, list) else [said]) + [
    f"The machine held another working copy or repository at {path}; its changes were left there."
    for path in sys.argv[1].splitlines()
]
json.dump(report, open("report.json", "w"))
' "$1"
}
# Commit what the engine had changed but not committed, staged or not, under dev-org's own message.
keep_leftovers() {
    rm -f $home/work/.git/index.lock
    # A repository made inside this one would be packed as a submodule, which the hub refuses. One
    # without a commit stops git from staging anything at all, so each is left out from the start.
    local copy left_out=(':(exclude).devorg')
    while IFS= read -r copy; do
        case "$copy" in $home/work/*) ;; *) continue ;; esac
        copy=${copy#$home/work/}
        left_out+=(":(exclude,literal)$copy")
        work_git reset --quiet -- ":(literal)$copy" # the engine may have staged it itself
    done <<<"$copies"
    work_git add -A -- . "${left_out[@]}"
    work_git diff --cached --quiet && return 0
    { cat leftover.md && work_git diff --cached --name-only | sed 's/^/- /'; } |
        work_git commit --quiet -F -
}
pack_work() {
    work_git bundle create --quiet $home/out.bundle HEAD && as_agent cat $home/out.bundle >out.bundle
}
copies=$(other_copies) || true
[ -z "$copies" ] || echo "other working copies or repositories on this machine: $copies"
keep_leftovers || echo "the engine's uncommitted changes could not be kept"
pack_work || {
    echo "the engine's work could not be packed"
    [ "$ended" -ne 0 ] || exit 1
}
as_agent cat $home/work/.devorg/report.json >report.json 2>/dev/null || echo '{}' >report.json
[ -z "$copies" ] || report_copies "$copies" || echo "the other working copies are not in the report"
exit "$ended"
"""
)

__all__ = [
    "KEY_FILE",
    "LEFTOVER_FILE",
    "MANDATE_FILE",
    "NO_INTERNET",
    "OUT_OF_TIME",
    "PROXY_FILE",
    "PROXY_SCRIPT",
    "REPORT_FILE",
    "ROOM_FILE",
    "ROOM_SCRIPT",
    "WORK_HERE_RULE",
]
