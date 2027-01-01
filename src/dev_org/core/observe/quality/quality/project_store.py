"""Where a project other than dev-org keeps its quality documents and history (issue #3213).

One state folder can serve several projects. Each gets a folder of its own, so
no project is drawn with another's grades, and thinning one history to a commit
a day never drops another's. dev-org's own places stay in :mod:`.measure`.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from dev_org.core.generation.build.runner import _git as runner_git
from dev_org.core.observe.quality.quality.measure import DOCUMENTS_DIR, HISTORY_FILE
from dev_org.foundation.state import forms


def _home(checkout: Path) -> Path:
    """The folder of the project's main checkout, the same for every working copy of it."""
    try:
        common = runner_git(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir")
    except OSError, subprocess.CalledProcessError:
        return checkout.resolve()
    git_dir = Path(common.strip()).resolve()
    return git_dir.parent if git_dir.name == ".git" else git_dir


def _folder(checkout: Path) -> Path:
    home = _home(checkout)
    mark = hashlib.sha256(str(home).encode()).hexdigest()[:8]
    return forms.quality_project_dir(f"{home.name}-{mark}")


def documents_folder(checkout: Path) -> Path:
    """The folder of the project's whole documents, one per measured commit."""
    return _folder(checkout) / DOCUMENTS_DIR


def history_file(checkout: Path) -> Path:
    """The project's quality history, one line per recorded commit."""
    return _folder(checkout) / HISTORY_FILE
