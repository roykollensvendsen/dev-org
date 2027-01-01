"""One guard: dev-org's own folders are defined in forms and nowhere else (GEN-R37).

The specification (GEN-R37) says every path dev-org keeps is defined once, in
``dev_org.foundation.state.forms``. Delivery t-GH-647 routed the six callers that had
worked out the two folders on their own through ``forms``; before that, their
disagreement on whether ``XDG_*`` moves them let a check stop the live loop
and broke deliveries on 14 December. Nothing keeps the convention beyond this
test: a rule nothing enforces is not followed by an engine either, so we scan
the source for a module that builds a dev-org folder itself.

A folder is "built itself" when a module outside ``forms`` puts a home source
(``Path.home()``, ``os.environ`` HOME, or an ``XDG_*`` folder) next to a
component of dev-org's own folders (``dev-org``, ``.config``, ``.local``). The
test names the file, the line and the ``forms`` function to use instead. A
short allow list carries the places that deliberately must not route through
``forms``, each with its reason in the list.
"""

from __future__ import annotations

import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).parent.parent
SRC = ROOT / "src" / "dev_org"
FORMS = SRC / "foundation" / "state" / "forms.py"

#: A home source that could anchor a hand-built dev-org path (GEN-R37).
HOME_SOURCE = re.compile(
    r"Path\.home\(\)|os\.environ\[[^\[\]]*HOME|os\.environ\.get\([\"']HOME[\"']|XDG_CONFIG_HOME|XDG_STATE_HOME"
)
#: A component of dev-org's two folders (DEL-R28), used with a home source.
FOLDER_COMPONENT = re.compile(r"dev-org|\.config\b|\.local\b")

#: The places that must keep their own path, keyed by module and function name.
#: Each is deliberate: ``core.log.operator_place`` is fixed to the home folder
#: on purpose by LOG-R9 (a test moves XDG, and the refusal must still name the
#: real log); the two ``agents`` entries are the engine's own store under
#: ``~/.local/...``; ``generation_switch.temporary_home`` gives a candidate a
#: throwaway two-folder home, never dev-org's real folders.
ALLOW_LIST: dict[tuple[str, str | None], str] = {
    ("core/observe/log/log/store.py", "operator_place"): "fixed to the home folder on purpose by LOG-R9",
    (
        "adapters/agents/session_store.py",
        "opencode_store_path",
    ): "the engine's own store ~/.local/share/opencode",
    (
        "adapters/agents/session_steer.py",
        "__init__",
    ): "the engine's own registration file ~/.local/state/opencode",
    ("core/generation/switch/generation_switch.py", "temporary_home"): (
        "a candidate's throwaway home, never dev-org's real folders (GEN-R31)"
    ),
}


def _doc_spans(tree: ast.Module) -> set[int]:
    """Line numbers of module, function and class docstring text."""
    doc_lines: set[int] = set()
    if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant):
        d = tree.body[0].value
        doc_lines.update(range(d.lineno, (d.end_lineno or d.lineno) + 1))
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.ClassDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        ):
            doc = node.body[0].value
            doc_lines.update(range(doc.lineno, (doc.end_lineno or doc.lineno) + 1))
    return doc_lines


def _line_owner(lineno: int, funcs: list[tuple[str, int, int]]) -> str | None:
    """The innermost function that contains a line, or None at module level."""
    owner, owner_start = None, -1
    for name, start, end in funcs:
        if start <= lineno <= end and start >= owner_start:
            owner, owner_start = name, start
    return owner


def _code_units(source: str) -> dict[str, list[tuple[int, str]]]:
    """Map each dev-org function to the code lines that build its paths.

    Returns ``{function_name: [(line_number, code_line), ...]}`` where a
    function's lines are only its executable code — comments, blank lines and
    docstring text are dropped, so a help string that merely says
    ``~/.config/dev-org/...`` is never mistaken for a line building the folder.
    Functions are found by the real parser (``ast``), so a method belongs to
    its own unit and the allow list can name one function precisely.
    """
    tree = ast.parse(source)
    funcs = [
        (n.name, n.lineno, n.end_lineno or n.lineno) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
    ]
    doc_lines = _doc_spans(tree)
    units: dict[str, list[tuple[int, str]]] = {}
    module_owned: list[tuple[int, str]] = []
    for i, raw in enumerate(source.splitlines()):
        lineno = i + 1
        code = raw.split("#", 1)[0].rstrip()
        if not code.strip() or lineno in doc_lines:
            continue
        owner = _line_owner(lineno, funcs)
        if owner is not None:
            units.setdefault(owner, []).append((lineno, code))
        else:
            module_owned.append((lineno, code))
    if module_owned:
        units["<module>"] = module_owned
    return units


def _offenders(source: str) -> list[tuple[int, str, str, str]]:
    """Every ``(line, function, snippet, form)`` that builds a dev-org folder.

    A unit is an offender when one of its code lines carries a home or XDG
    source and another of its code lines carries a folder component (the two
    may sit on neighbouring lines of one expression). ``form`` is the
    ``forms`` function the module should call instead. Entries on the allow
    list are skipped so the guard names only what must be fixed.
    """
    found: list[tuple[int, str, str, str]] = []
    for name, coded in _code_units(source).items():
        lines = [line for _, line in coded]
        joined = "\n".join(lines)
        if not (HOME_SOURCE.search(joined) and FOLDER_COMPONENT.search(joined)):
            continue
        form = "config_dir" if ".config" in joined or "XDG_CONFIG_HOME" in joined else "state_dir"
        for lineno, line in coded:
            if HOME_SOURCE.search(line):
                found.append((lineno, name, line.strip(), form))
                break
        else:
            found.append((coded[0][0], name, coded[0][1].strip(), form))
    return found


def test_no_module_builds_a_dev_org_folder_itself():
    """The two folders come from forms (GEN-R37); an outlaw is named with a fix.

    ``forms.state_dir`` and ``forms.config_dir`` are the one home of the two
    DEL-R28 folders. A module that reaches for ``Path.home()``, HOME, or an
    ``XDG_*`` folder next to ``dev-org``/``.config``/``.local`` is working the
    layout out again — exactly the drift t-GH-647 ended; this test keeps it
    from returning.
    """
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        if "__pycache__" in path.parts or path == FORMS:
            continue
        rel = str(path.relative_to(SRC))
        if "tests" in path.relative_to(SRC).parts:
            continue  # a module's own tests are not the module (they set up their own homes)
        for lineno, name, snippet, form in _offenders(path.read_text()):
            if (rel, name) not in ALLOW_LIST:
                offenders.append(f"{rel}:{lineno} ({name}): {snippet!r} -> use forms.{form}()")
    assert not offenders, (
        "these build a dev-org folder themselves; take the folder from "
        "dev_org.foundation.state.forms (GEN-R37): " + "; ".join(offenders)
    )


def test_the_guard_catches_every_pattern_from_a_sample_source():
    """Each home source next to a folder component is an offender (GEN-R37).

    A sample string stands in for a real module, so a loosening of the pattern
    cannot silently widen the rule without this test noticing.
    """
    samples = [
        (
            'private_path = Path.home() / ".local" / "state" / "dev-org"',
            "state_dir",
        ),
        (
            'home = os.environ["HOME"]\nreturn Path(home) / ".config" / "dev-org"',
            "config_dir",
        ),
        (
            'xdg = os.environ.get("XDG_CONFIG_HOME")\nreturn Path(xdg) / "dev-org"',
            "config_dir",
        ),
        (
            'xdg = os.environ.get("XDG_STATE_HOME")\nreturn Path(xdg) / "dev-org"',
            "state_dir",
        ),
    ]
    for sample, form in samples:
        hit = _offenders(sample)
        assert hit, f"guard missed: {sample}"
        assert hit[0][3] == form, f"guard named the wrong form for: {sample}"


def test_the_guard_leaves_a_clean_module_alone():
    """Home sources without a folder component, or forms itself, stay clean."""
    clean = [
        'env["XDG_STATE_HOME"] = str(self.state_home)',  # a seam, not a folder
        "# help text only: ~/.config/dev-org/config.toml",  # comment, no code
        "return forms.state_dir()",  # already routed
        # a display helper whose home path builds no dev-org folder:
        'def _home_path(folder):\n    return "~/" + str(folder.relative_to(pathlib.Path.home()))',
    ]
    for text in clean:
        assert not _offenders(text), f"guard false-positives: {text}"
