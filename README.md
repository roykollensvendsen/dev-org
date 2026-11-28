# dev-org

dev-org is a modular framework for autonomous organizations of coding agents.
It is designed to coordinate agents from different engines through shared tasks,
messages, explicit permissions, and observable work records.

The authoritative requirements are in the
[system specification](dev-org-specification.md). Start with the
[architecture diagrams](docs/architecture/system-diagrams.md) for the
details. The system is not implemented yet; the repository currently contains
the specification, design material, and development scaffolding.

## Development

The chosen implementation baseline is Python 3.14, FastAPI, and Pydantic 2.
The first implementation milestone is a small, runnable end-to-end slice, as
defined by the specification's delivery plan.

The command line exists as a skeleton and runs the fast checks:

```console
$ dev-org check
All checks passed!
```

`dev-org init` is the engine-independent startup operation described in the
specification; it is not implemented yet:

```console
$ dev-org init
dev-org init: not implemented yet; issue #4 defines the startup contract
```

`dev-org deliver` runs one live delivery — a real issue to a real PR — using
the GitHub App credentials in `~/.config/dev-org/` and OpenCode as the
engine. The runnable example is a dry run (it opens nothing):

```console
$ dev-org deliver --issue 77 --dry-run
dev-org deliver: would deliver GH-77 on roykollensvendsen/dev-org (dry run, no PR)
```

<!-- not run: needs the GitHub App id and key, and opens a real PR -->
```bash
dev-org deliver --issue 77
# -> dev-org deliver: GH-77 -> PR #78 on devorg-t-GH-77-fix
```

<!-- not run: setup instructions for a fresh clone -->
```bash
git clone https://github.com/roykollensvendsen/dev-org.git
cd dev-org
uv sync --all-extras
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the change workflow and CI gates.
The repository-specific agent instructions are in [AGENTS.md](AGENTS.md), and
the detailed work protocol is in
[docs/development/work-protocol.md](docs/development/work-protocol.md).

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE).
