"""``dev-org deploy`` sets up or upgrades a hub on another machine (issue #1433)."""

from __future__ import annotations

import inspect

from dev_org import cli
from dev_org.adapters.gateway import ssh_host
from dev_org.adapters.gateway.ssh_host import Ran, SshHost
from dev_org.core.observe.quality.quality import profile
from dev_org.entries.commands import deploy
from dev_org.model.contracts.adapter_contracts import host as contract
from dev_org.service.hosts import host_choice


def test_the_core_defines_the_machine_and_the_service_layer_picks_ssh(tmp_path, monkeypatch):
    """Issue #3596 AC1: run a script, copy a file, and each result; ``host_choice`` picks SSH."""
    assert profile.CLEAN.layer_of("model.contracts.adapter_contracts") == "core-common"
    assert profile.CLEAN.members["service.hosts.host_choice"] == "service"
    assert "dev_org.adapters.gateway" not in inspect.getsource(contract)
    assert deploy.remote_machine is host_choice.remote_machine

    fake = FakeSsh()
    monkeypatch.setattr(ssh_host.SshHost.__init__, "__defaults__", (fake,))
    machine: contract.RemoteMachine = host_choice.remote_machine("hub-box")
    assert isinstance(machine, SshHost)
    assert machine.host == "hub-box"
    results: list[contract.RemoteRan] = [machine.script("true\n"), machine.copy(tmp_path / "key", "key")]
    assert [(ran.code, ran.out) for ran in results] == [(0, ""), (0, "")]
    assert [argv[0] for argv in fake.calls] == ["ssh", "scp", "ssh"]


class FakeSsh:
    """Records every ssh/scp command; ``has_hub`` decides the answer to the hub probe."""

    def __init__(self, *, has_hub: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.has_hub = has_hub

    def __call__(self, argv: list[str]) -> Ran:
        self.calls.append(argv)
        if argv[0] == "ssh" and "test -d" in argv[-1]:
            return Ran(0 if self.has_hub else 1, "")
        return Ran(0, "")

    @property
    def scripts(self) -> list[str]:
        return [argv[-1] for argv in self.calls if argv[0] == "ssh"]

    @property
    def copies(self) -> list[list[str]]:
        return [argv for argv in self.calls if argv[0] == "scp"]


def _deploy(fake: FakeSsh, tmp_path, *, app_id: str | None = "12345") -> int:
    key = tmp_path / "dev-org-app.pem"
    key.write_text("not a real key\n")
    host = SshHost("hub-box", runner=fake)
    source = "https://example.test/dev-org.git"
    return deploy.run_deploy(host, "acme/widgets", source=source, key=key, app_id=app_id)


def test_deploy_installs_configures_copies_key_and_starts_loop(tmp_path):
    fake = FakeSsh()
    assert _deploy(fake, tmp_path) == 0
    every = "\n".join(fake.scripts)
    assert all("BatchMode=yes" in argv and "hub-box" in argv for argv in fake.calls if argv[0] == "ssh")
    assert "git clone --quiet https://example.test/dev-org.git" in every
    assert "uv sync --all-extras" in every
    assert '"$HOME/dev-org-hub/widgets"' in every
    assert 'mkdir -p "$hub/config" "$hub/state"' in every
    assert "GITHUB_APP_ID=12345" in every
    assert "running_at_once = 1" in every
    [copy] = fake.copies
    assert copy[-2].endswith("dev-org-app.pem")
    assert copy[-1] == "hub-box:dev-org-hub/widgets/config/dev-org-app.pem"
    assert any("chmod 600" in script for script in fake.scripts)
    assert "systemctl --user enable --now dev-org-hub-widgets.service" in every


def test_deploy_refuses_without_an_app_id_and_touches_nothing(tmp_path):
    fake = FakeSsh()
    assert _deploy(fake, tmp_path, app_id=None) == 1
    assert fake.copies == []
    assert len(fake.scripts) == 1  # only the probe for an existing hub


def test_user_service_starts_the_loop_again_after_a_restart(tmp_path):
    fake = FakeSsh()
    _deploy(fake, tmp_path)
    service = next(script for script in fake.scripts if "systemd/user" in script)
    unit = deploy.unit_file("acme/widgets", "widgets")
    assert unit in service
    assert "WantedBy=default.target" in unit
    assert "Restart=on-failure" in unit
    assert "Environment=DEVORG_CONFIG_DIR=%h/dev-org-hub/widgets/config" in unit
    assert "Environment=DEVORG_STATE_DIR=%h/dev-org-hub/widgets/state" in unit
    assert "ExecStart=%h/dev-org-hub/widgets/dev-org/.venv/bin/dev-org work --loop" in unit
    assert "--repo acme/widgets" in unit
    assert "loginctl enable-linger" in service
    assert "systemctl --user daemon-reload" in service


def test_deploy_again_upgrades_in_place_and_keeps_config_and_trace(tmp_path):
    fake = FakeSsh(has_hub=True)
    assert _deploy(fake, tmp_path) == 0
    every = "\n".join(fake.scripts)
    assert 'dev-org" upgrade --checkout' in every
    assert "git clone" not in every
    assert "config.toml" not in every
    assert "keys.env" not in every
    assert "rm " not in every
    assert fake.copies == []
    assert "systemctl --user enable --now dev-org-hub-widgets.service" in every


def test_first_install_keeps_a_config_already_on_the_host():
    script = deploy.install_script("widgets", "https://example.test/dev-org.git", "1")
    assert '[ -e "$hub/config/config.toml" ] ||' in script
    assert '[ -e "$hub/config/keys.env" ] ||' in script


def test_failed_step_stops_the_deploy(tmp_path):
    class Failing(FakeSsh):
        def __call__(self, argv: list[str]) -> Ran:
            ran = super().__call__(argv)
            if argv[0] == "ssh" and "git clone" in argv[-1]:
                return Ran(1, "no route to host")
            return ran

    fake = Failing()
    assert _deploy(fake, tmp_path) == 1
    assert fake.copies == []


def test_deploy_without_a_host_says_how_to_call_it(capsys):
    args = cli.build_parser().parse_args(["deploy"])
    assert deploy.deploy(args) == 1
    assert "dev-org deploy <ssh-host>" in capsys.readouterr().out


def test_cli_parses_deploy():
    args = cli.build_parser().parse_args(["deploy", "hub-box", "--repo", "acme/widgets", "--app-id", "7"])
    assert (args.host, args.repo, args.app_id) == ("hub-box", "acme/widgets", "7")
