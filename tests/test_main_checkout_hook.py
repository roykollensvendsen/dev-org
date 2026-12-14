"""The pre-commit hook refuses a commit made in the main checkout (t-GH-260).

Dev sessions committed directly in the main checkout (delivery-process-review
section 3, F5) because nothing detected it. The rule is: every commit belongs
to an isolated git worktree, and the main checkout refuses one. The refusal
is the main checkout on its main branch: a linked worktree's `.git` is a
one-line pointer file, and a clone on a delivery branch has a directory
`.git` but is a legitimate delivery working copy, so only the original
checkout sitting on `main` is refused. The detection is tested end-to-end
through real commits rather than by reading the hook's text.
"""

import functools
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).parent.parent


def _hook(precommit: pathlib.Path):
    """A subprocess.run bound to a directory, never failing on the hook itself.

    The commit we assert on may be refused (the point of the main-checkout
    test), so the command that invokes the hook must not raise on a non-zero
    exit; the return code is the result.
    """
    return functools.partial(subprocess.run, cwd=precommit, capture_output=True, text=True)


def _hooks_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    """A temp hooks directory holding only the real pre-commit hook.

    The repository's own `.githooks` also carries a `commit-msg` hook that
    reads scripts relative to the repository root; a throwaway checkout has no
    such scripts, so isolating the pre-commit hook keeps the test focused on
    the detection this issue is about while still running the real hook file.
    """
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    shutil.copy(ROOT / ".githooks/pre-commit", hooks / "pre-commit")
    return hooks


def _init(root: pathlib.Path) -> pathlib.Path:
    """A throwaway repository rooted at ``root``, with no hook armed yet.

    Returning the temp hooks directory lets each test arm the hook at the
    moment the attempt it is testing begins, so a scaffolding commit (the
    branch point a worktree needs before it exists) is never hook-gated.
    """
    run = functools.partial(subprocess.run, cwd=root, check=True, capture_output=True, text=True)
    run(["git", "init", "-q", "-b", "main"])
    run(["git", "config", "user.email", "test@example.com"])
    run(["git", "config", "user.name", "A Test"])
    return _hooks_dir(root)


def _arm(hooks: pathlib.Path) -> None:
    """Turn the pre-commit hook on for the repository that owns ``hooks``.

    The hooks directory lives inside the repository working tree, so its parent
    is the repo root and git config runs there. core.hooksPath is read through
    the repository's shared config, so arming once covers the primary checkout
    and every worktree of that repository. The path is absolute so a worktree
    finds the hook file even though the temp hooks directory itself is
    untracked and thus absent from the worktree.
    """
    subprocess.run(
        ["git", "config", "core.hooksPath", str(hooks)],
        cwd=hooks.parent,
        check=True,
        capture_output=True,
    )


def test_a_commit_in_the_main_checkout_is_refused(tmp_path):
    """A primary checkout's .git is a directory, so the main checkout refuses."""
    hooks = _init(tmp_path)
    _arm(hooks)
    run = _hook(tmp_path)
    (tmp_path / "a.txt").write_text("one")
    subprocess.run(["git", "add", "a.txt"], cwd=tmp_path, check=True)

    result = run(["git", "commit", "-qm", "feat: add a file"])

    assert result.returncode != 0
    assert "main checkout" in result.stderr


def test_a_commit_in_a_linked_worktree_is_allowed(tmp_path):
    """A linked worktree's .git is a file, so the hook lets the delivery commit."""
    root = tmp_path / "repo"
    root.mkdir()
    hooks = _init(root)
    # A base commit lands first while the hook is still off, so the worktree
    # has a branch point to check out; the hook-gated commit under test is the
    # one inside the worktree below.
    (root / "base.txt").write_text("base")
    subprocess.run(["git", "add", "base.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "feat: commit a base branch point"], cwd=root, check=True)

    worktree = tmp_path / "wt"
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "devorg-t-260", str(worktree)],
        cwd=root,
        check=True,
    )
    _arm(hooks)

    wrun = _hook(worktree)
    (worktree / "a.txt").write_text("one")
    subprocess.run(["git", "add", "a.txt"], cwd=worktree, check=True)
    result = wrun(["git", "commit", "-qm", "feat: deliver in the worktree"])

    assert result.returncode == 0, result.stderr


def test_a_commit_in_a_clone_on_a_delivery_branch_is_allowed(tmp_path):
    """A clone on a delivery branch is a delivery working copy, not the main checkout.

    The runner's delivery clone (the shared checkout dev-org keeps in its state
    folder) has a directory ``.git`` exactly like the main checkout, but it
    sits on a delivery branch. Refusing it would block every delivery (the
    failure this hook caused on t-GH-260): the hook must allow a
    directory-``.git`` that is not on ``main``, and refuse only the main
    checkout on its main branch.
    """
    root = tmp_path / "clone"
    root.mkdir()
    hooks = _init(root)
    # A base commit lands while the hook is still off, so the clone has a
    # branch point; then a delivery branch is created and checked out, which
    # is where the hook-gated commit happens below.
    (root / "base.txt").write_text("base")
    subprocess.run(["git", "add", "base.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "feat: commit a base branch point"], cwd=root, check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "devorg-t-260"], cwd=root, check=True)
    _arm(hooks)

    run = _hook(root)
    (root / "a.txt").write_text("one")
    subprocess.run(["git", "add", "a.txt"], cwd=root, check=True)
    result = run(["git", "commit", "-qm", "feat: deliver from the clone"])

    assert result.returncode == 0, result.stderr
