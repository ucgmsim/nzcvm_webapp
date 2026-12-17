"""A fake Mantle: a folder tree, stand-in commands and their recorded state."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy/mantle"
FAKE_COMMANDS = Path(__file__).with_name("fake_mantle.py")
COMMANDS = [
    "chown",
    "curl",
    "docker",
    "hostname",
    "id",
    "install",
    "journalctl",
    "mountpoint",
    "sleep",
    "sudo",
    "systemctl",
    "systemd-analyze",
]

RELEASE_ID = "20261218"
BACKEND_ID = "sha256:0f3c9f872a8f4e82440c05830409517b79c76006839bd6f68d486119333e6b0c"
FRONTEND_ID = "sha256:9d9d546d6b0b0d072d35a9ebf14809e99e024f358020b8684128dea68ffa3df9"
SERVICE = "nzcvm_webapp.service"
# The parts of the unit on Mantle that matter: its start and stop use the RAID.
OLD_UNIT = """\
[Service]
Type=oneshot
ExecStartPre=/usr/bin/git -C /mnt/mantle_data/nzcvm_webapp/src/nzcvm_data pull
ExecStart=docker compose -f /mnt/mantle_data/nzcvm_webapp/docker-compose.yml up -d
ExecStop=docker compose -f /mnt/mantle_data/nzcvm_webapp/docker-compose.yml down

[Install]
WantedBy=default.target
"""
NEW_UNIT = (DEPLOY / f"releases/{RELEASE_ID}/{SERVICE}").read_text()
OLD_BACKEND = {
    "image": BACKEND_ID,
    "status": "running",
    "health": "",
    "restart": "always",
    "label": "",
    "project": "nzcvm_webapp",
    "port": "",
}
OLD_FRONTEND = {**OLD_BACKEND, "image": FRONTEND_ID, "port": "8888"}


class Mantle:
    """The fake server that one test works on."""

    def __init__(self, folder: Path):
        self.root = folder / "root"
        self.fake = folder / "fake"
        self.bin = folder / "bin"
        for path in (self.fake, self.bin):
            path.mkdir()
        for command in COMMANDS:
            (self.bin / command).symlink_to(FAKE_COMMANDS)
        self.app = self.root / "mnt/new_data/web_apps/nzcvm_webapp"
        self.release = self.app / "releases" / RELEASE_ID
        self.data = self.app / "data/nzcvm_data-f8fc1c9"
        self.unit = self.root / "etc/systemd/system" / SERVICE
        self.unit.parent.mkdir(parents=True)
        (self.root / "mnt/new_data/web_apps/staging").mkdir(parents=True)
        (self.root / "home").mkdir()
        self.unit.write_text(OLD_UNIT)
        self.save(
            {
                "host": "mantle",
                "uid": 0,
                "mounted": True,
                "docker_delays": 0,
                "images": [BACKEND_ID, FRONTEND_ID],
                "containers": {
                    "nzcvm_webapp_backend": OLD_BACKEND,
                    "nzcvm_webapp_frontend": OLD_FRONTEND,
                },
                "service": "failed",
                "enabled": True,
                "loaded_unit": OLD_UNIT,
                "faults": [],
                "trials": 0,
                "renames": 0,
            }
        )

    @property
    def state(self) -> dict:
        """The state now. Change it with ``update``."""
        return json.loads((self.fake / "state.json").read_text())

    def save(self, state: dict) -> None:
        (self.fake / "state.json").write_text(json.dumps(state))

    def update(self, **changes: object) -> None:
        """Change the state before a script runs."""
        self.save({**self.state, **changes})

    @property
    def records(self) -> list[SimpleNamespace]:
        """Every call made to a stand-in, with its settings and unit."""
        log = self.fake / "calls.jsonl"
        lines = log.read_text().splitlines() if log.exists() else []
        return [SimpleNamespace(**json.loads(line)) for line in lines]

    @property
    def calls(self) -> list[list[str]]:
        return [record.argv for record in self.records]

    @property
    def env(self) -> dict[str, str]:
        return {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.fake),
            "LANG": "C.UTF-8",
            "NZCVM_WEBAPP_TEST_ROOT": str(self.root),
            "FAKE_MANTLE_DIR": str(self.fake),
        }

    def run(self, script: Path, *args: str) -> subprocess.CompletedProcess:
        """Run a whole script, and fail on a call that should never happen."""
        result = subprocess.run(
            ["bash", str(script), *args],
            check=False,
            env=self.env,
            cwd="/",
            capture_output=True,
            text=True,
            timeout=60,
            start_new_session=True,
        )
        self.check_no_violations(result.stdout + result.stderr)
        return result

    def check_no_violations(self, output: str = "") -> None:
        log = self.fake / "violations"
        if log.exists():
            pytest.fail(f"{log.read_text()}\n{output}")

    def install_release(self) -> Path:
        """Put the release and a small data folder where the installer would."""
        self.release.mkdir(parents=True)
        for source in (
            *DEPLOY.glob("*.sh"),
            DEPLOY / "compose.yml",
            *(DEPLOY / "releases" / RELEASE_ID).iterdir(),
        ):
            shutil.copy(source, self.release)
        self.data.mkdir(parents=True)
        (self.data / "nzcvm_registry.yaml").write_text("tomography: []\n")
        return self.release

    def switch_to_release(self) -> Path:
        """Reach the state that a successful installation leaves."""
        self.install_release()
        (self.release / f"previous-{SERVICE}").write_text(OLD_UNIT)
        self.unit.write_text(NEW_UNIT)
        kept = {"status": "exited", "restart": "no"}
        ours = {
            "health": "healthy",
            "restart": "no",
            "label": SERVICE,
            "project": "nzcvm_webapp_release",
        }
        self.update(
            containers={
                "nzcvm_webapp_backend-pre-move": {**OLD_BACKEND, **kept},
                "nzcvm_webapp_frontend-pre-move": {**OLD_FRONTEND, **kept},
                "nzcvm_webapp_backend": {**OLD_BACKEND, **ours},
                "nzcvm_webapp_frontend": {**OLD_FRONTEND, **ours},
            },
            loaded_unit=NEW_UNIT,
            service="active",
        )
        return self.release

    @property
    def calls_that_change_anything(self) -> list[list[str]]:
        reading = {
            "curl",
            "hostname",
            "id",
            "journalctl",
            "mountpoint",
            "sleep",
            "systemd-analyze",
        }
        harmless = ("info", "inspect", "ls", "exec", "df")
        return [
            call
            for call in self.calls
            if call[0] not in reading | {"sudo"}
            and not (call[0] == "docker" and any(word in call for word in harmless))
            and not (call[0] == "systemctl" and call[1] in {"is-active", "show"})
        ]

    def snapshot(self) -> dict:
        """Everything a script could have changed on this server."""
        files = {
            str(path.relative_to(self.root)): (
                path.stat().st_mode,
                path.read_bytes() if path.is_file() else None,
            )
            for path in sorted(self.root.rglob("*"))
        }
        kept = ("containers", "images", "service", "enabled", "loaded_unit")
        return {"files": files, **{key: self.state[key] for key in kept}}


@pytest.fixture
def mantle(tmp_path: Path) -> Mantle:
    assert "NZCVM_WEBAPP_TEST_ROOT" not in os.environ
    return Mantle(tmp_path)
