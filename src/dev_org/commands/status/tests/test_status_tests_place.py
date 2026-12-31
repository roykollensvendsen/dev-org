"""The status commands' health and show tests lie beside their code (MOD-R1, issue #6261).

They lay in the shared ``tests/`` folder, then in the gateway and steering
folders after the bulk move; their code is ``dev_org.commands.status``.
"""

from __future__ import annotations

from pathlib import Path

from dev_org.commands.status import show_render

HERE = Path(__file__).parent
ROOT = HERE.parents[4]
MOVED = ("test_health.py", "test_cli_show.py")
OLD_FOLDERS = ("tests", "src/dev_org/gateway/tests", "src/dev_org/steer/tests")


def test_the_health_and_show_tests_lie_in_the_status_folder_alone() -> None:
    assert show_render.__name__.startswith("dev_org.commands.status")
    missing = sorted(name for name in MOVED if not (HERE / name).is_file())
    assert missing == [], f"these moved status tests are gone: {missing}"
    left = sorted(
        f"{folder}/{name}" for folder in OLD_FOLDERS for name in MOVED if (ROOT / folder / name).is_file()
    )
    assert left == [], f"move these beside the status code: {left}"
