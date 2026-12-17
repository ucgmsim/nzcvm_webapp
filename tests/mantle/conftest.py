"""A fake Mantle: a folder tree, stand-in commands and their recorded state."""

import hashlib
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
        self.bundle = (
            self.root
            / "mnt/new_data/web_apps/nzcvm_webapp/staging"
            / f"nzcvm_webapp-{RELEASE_ID}"
        )
        self.unit.parent.mkdir(parents=True)
        self.bundle.parent.mkdir(parents=True)
        (self.root / "home").mkdir()
        self.unit.write_text(OLD_UNIT)
        self.extra_env: dict[str, str] = {}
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
            **self.extra_env,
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

    def run_from_closed_folder(
        self, script: Path, *args: str
    ) -> subprocess.CompletedProcess:
        """Run a script from a folder that the service's account cannot enter."""
        closed = self.fake / "closed"
        closed.mkdir()
        starter = self.fake / "from-closed.sh"
        starter.write_text(f'cd "{closed}"; chmod 000 .; exec bash "$@"\n')
        try:
            return self.run(starter, str(script), *args)
        finally:
            closed.chmod(0o700)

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

    def stage_bundle(self) -> Path:
        """Stage a real bundle with a small data folder; return the installer."""
        subprocess.run(
            ["bash", str(DEPLOY / "make-bundle.sh"), RELEASE_ID, str(self.bundle)],
            check=True,
            capture_output=True,
        )
        data = self.bundle / "nzcvm_data-f8fc1c9"
        (data / "tomography").mkdir(parents=True)
        (data / "nzcvm_registry.yaml").write_text("tomography: []\n")
        (data / "tomography/ep2020.h5").write_text("velocities\n")
        sums = self.checksums(data, "./nzcvm_registry.yaml", "./tomography/ep2020.h5")
        (self.bundle / "data.sha256").write_text(sums)
        # As on Mantle, where only arr65 can read the staging folder.
        for path in (data, *data.rglob("*")):
            path.chmod(0o700 if path.is_dir() else 0o600)
        self.sign_bundle()
        return self.bundle / "install-public.sh"

    def sign_bundle(self) -> None:
        """Write SHA256SUMS for the bundle's files as they are now."""
        names = sorted(
            path.name
            for path in self.bundle.iterdir()
            if path.is_file() and path.name != "SHA256SUMS"
        )
        sums = self.checksums(self.bundle, *names)
        (self.bundle / "SHA256SUMS").write_text(sums)

    @staticmethod
    def checksums(folder: Path, *names: str) -> str:
        return "".join(
            f"{hashlib.sha256((folder / name).read_bytes()).hexdigest()}  {name}\n"
            for name in names
        )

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
