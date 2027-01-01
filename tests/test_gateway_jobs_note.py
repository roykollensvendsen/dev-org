"""The note on the gateway's jobs names every file it splits (issue #4094)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT / "src" / "dev_org" / "adapters" / "gateway"
NOTE = ROOT / "docs" / "design" / "gateway-jobs.md"
OWN_FOLDERS = {"github", "board_read", "contracts", "tests", "__pycache__"}


def _job_rows() -> list[str]:
    lines = NOTE.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line.startswith("| It ")]


def _split_names() -> list[str]:
    folders = [path for path in GATEWAY.iterdir() if path.is_dir()]
    kept = [path.name + "/" for path in folders if path.name not in OWN_FOLDERS]
    return [path.name for path in GATEWAY.glob("*.py")] + kept


def _named(name: str, rows: str) -> bool:
    return f"`{name}" in rows or f"/{name}`" in rows


def test_every_gateway_file_is_named_by_one_job() -> None:
    rows = "\n".join(_job_rows())
    missing = [name for name in _split_names() if not _named(name, rows)]
    assert not missing, f"docs/design/gateway-jobs.md names no job for {missing}"


def test_each_job_is_one_sentence_without_and() -> None:
    jobs = [row.split("|")[1].strip() for row in _job_rows()]
    assert jobs
    assert [job for job in jobs if " and " in job or job.count(".") != 1] == []


def test_the_moved_job_has_its_own_folder() -> None:
    assert (GATEWAY / "outside_agents" / "a2a.py").is_file()
    assert (GATEWAY / "outside_agents" / "module.toml").is_file()
    assert not (GATEWAY / "a2a.py").exists()


def test_the_module_list_shows_the_moved_job() -> None:
    page = ROOT / "docs" / "design" / "module-map.md"
    assert "dev_org.adapters.gateway.outside_agents" in page.read_text(encoding="utf-8")


def test_no_code_imports_the_old_address() -> None:
    sources = list((ROOT / "src").rglob("*.py")) + list((ROOT / "tests").glob("*.py"))
    old = "dev_org.adapters.gateway" + ".a2a"
    stale = [str(path) for path in sources if old in path.read_text(encoding="utf-8")]
    assert stale == []
