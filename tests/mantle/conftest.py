"""A fake Mantle: a folder tree, stand-in commands and their recorded state.

It starts with release 20261219 live, as installed by its own installer, and the
containers from before the move to the new drive kept beside it.
"""

import gzip
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy/mantle"
# The scripts of the release that is live on Mantle, as they are installed there.
PREVIOUS_SCRIPTS = Path(__file__).with_name("release_20261219")
FAKE_COMMANDS = Path(__file__).with_name("fake_mantle.py")
COMMANDS = [
    "chown",
    "curl",
    "df",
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

RELEASE_ID = "20261220"
PREVIOUS_ID = "20261219"
SERVICE = "nzcvm_webapp.service"


def settings(release: Path) -> dict[str, str]:
    """Read a release's deployment.env."""
    lines = (release / "deployment.env").read_text().splitlines()
    pairs = (line.split("=", 1) for line in lines if line and line[0] != "#")
    return {name: value.strip('"') for name, value in pairs}


NEW = settings(DEPLOY / "releases" / RELEASE_ID)
PREVIOUS = settings(DEPLOY / "releases" / PREVIOUS_ID)
BEFORE_THE_MOVE = settings(DEPLOY / "releases" / "20261218")
# What a release folder has if its deployment.env does not say.
MARKER = "nzcvm_registry.yaml"
CHECK_PATH = "model-versions/list"
BACKEND_ID = NEW["NZCVM_WEBAPP_BACKEND_IMAGE_ID"]
FRONTEND_ID = NEW["NZCVM_WEBAPP_FRONTEND_IMAGE_ID"]
NEW_UNIT = (DEPLOY / "releases" / RELEASE_ID / SERVICE).read_text()
PREVIOUS_UNIT = (DEPLOY / "releases" / PREVIOUS_ID / SERVICE).read_text()
# Kept since the move to the new drive. No script may touch them.
PRE_MOVE = {
    f"nzcvm_webapp_{part}-pre-move": {
        "image": BEFORE_THE_MOVE[f"NZCVM_WEBAPP_{part.upper()}_IMAGE_ID"],
        "status": "exited",
        "health": "",
        "restart": "no",
        "label": "",
        "project": "nzcvm_webapp",
        "port": "8888" if part == "frontend" else "",
        "scratch": "",
        "models": "",
        "engine": "",
        "data_tag": "",
    }
    for part in ("backend", "frontend")
}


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
        self.previous = self.app / "releases" / PREVIOUS_ID
        self.data = self.app / "data" / NEW["NZCVM_WEBAPP_DATA_NAME"]
        self.scratch = self.app / "scratch"
        self.container_tmp = self.fake / "container_tmp"
        self.container_tmp.mkdir()
        self.unit = self.root / "etc/systemd/system" / SERVICE
        self.unit.parent.mkdir(parents=True)
        self.bundle = self.app / "staging" / f"nzcvm_webapp-{RELEASE_ID}"
        self.bundle.parent.mkdir(parents=True)
        self.extra_env: dict[str, str] = {}
        self.put_release(PREVIOUS_ID)
        self.unit.write_text(PREVIOUS_UNIT)
        self.live = {**PRE_MOVE, **self.containers(PREVIOUS)}
        self.save(
            {
                "host": "mantle",
                "uid": 0,
                "mounted": True,
                "docker_delays": 0,
                "free": 4 * 1024**3,
                "images": [
                    PREVIOUS["NZCVM_WEBAPP_BACKEND_IMAGE_ID"],
                    PREVIOUS["NZCVM_WEBAPP_FRONTEND_IMAGE_ID"],
                ],
                "new_images": [BACKEND_ID, FRONTEND_ID],
                "new_release": RELEASE_ID,
                "containers": self.live,
                "container_tmp": str(self.container_tmp),
                "service": "active",
                "enabled": True,
                "loaded_unit": PREVIOUS_UNIT,
                "faults": [],
                "trials": 0,
            }
        )

    def containers(self, release: dict[str, str]) -> dict[str, dict]:
        """A release's two containers, as they are when it is live."""
        return {
            f"nzcvm_webapp_{part}": {
                "image": release[f"NZCVM_WEBAPP_{part.upper()}_IMAGE_ID"],
                "status": "running",
                "health": "healthy",
                "restart": "no",
                "label": SERVICE,
                "project": "nzcvm_webapp_release",
                "port": "8888" if part == "frontend" else "",
                "scratch": str(self.scratch),
                # What its site answers: release 2 a list of model versions,
                # later ones the engine and the data that they run.
                "models": release.get("NZCVM_WEBAPP_MODEL_VERSIONS", ""),
                "engine": release.get("NZCVM_WEBAPP_ENGINE_VERSION", ""),
                "data_tag": release.get("NZCVM_WEBAPP_DATA_TAG", ""),
            }
            for part in ("backend", "frontend")
        }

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

    def put_release(self, release_id: str) -> Path:
        """Put a release and a small data folder where an installer would."""
        release = self.app / "releases" / release_id
        release.mkdir(parents=True)
        # The previous release has its own scripts, which know nothing of this one.
        scripts = PREVIOUS_SCRIPTS if release_id == PREVIOUS_ID else DEPLOY
        for source in (
            *scripts.glob("*.sh"),
            scripts / "compose.yml",
            *(DEPLOY / "releases" / release_id).iterdir(),
        ):
            shutil.copy(source, release)
        values = settings(release)
        data = self.app / "data" / values["NZCVM_WEBAPP_DATA_NAME"]
        marker = data / values.get("NZCVM_WEBAPP_DATA_MARKER", MARKER)
        marker.parent.mkdir(parents=True)
        marker.write_text("{}\n")
        self.scratch.mkdir(exist_ok=True)
        return release

    def install_release(self) -> Path:
        """Have only the new release, not started, for tests of its service."""
        release = self.put_release(RELEASE_ID)
        self.update(containers={}, images=[BACKEND_ID, FRONTEND_ID])
        return release

    def stage_bundle(self) -> Path:
        """Stage a real bundle with a small data folder; return the installer."""
        commands = self.fake / "workstation"
        commands.mkdir()
        docker = commands / "docker"
        # What make-bundle.sh asks of the workstation's Docker.
        docker.write_text(
            '#!/bin/sh\ncase "$1 $2" in\n'
            '"image inspect") echo "$5" ;;\n'
            '"image save") shift 2; echo "$@" ;;\n*) exit 9 ;;\nesac\n'
        )
        docker.chmod(0o755)
        subprocess.run(
            ["bash", str(DEPLOY / "make-bundle.sh"), RELEASE_ID, str(self.bundle)],
            check=True,
            capture_output=True,
            env={"PATH": f"{commands}:/usr/bin:/bin"},
        )
        data = self.bundle / self.data.name
        files = (
            f"./{NEW['NZCVM_WEBAPP_DATA_MARKER']}",
            "./models/ep2020.zarr/zarr.json",
        )
        for name in files:
            (data / name).parent.mkdir(parents=True)
            (data / name).write_text("{}\n")
        sums = self.checksums(data, *files)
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
        """Reach the state that a successful update leaves."""
        self.put_release(RELEASE_ID)
        images = f"{BACKEND_ID} {FRONTEND_ID}\n".encode()
        (self.release / "images.tar.gz").write_bytes(gzip.compress(images))
        self.unit.write_text(NEW_UNIT)
        self.update(
            containers={**PRE_MOVE, **self.containers(NEW)},
            images=[*self.state["images"], BACKEND_ID, FRONTEND_ID],
            loaded_unit=NEW_UNIT,
            service="active",
        )
        return self.release

    def leave_unfinished_run(self, age_minutes: int = 0) -> Path:
        """Put a run's folder where the live release keeps it."""
        kept_in = Path(self.state["containers"]["nzcvm_webapp_backend"]["scratch"])
        output = kept_in / "some-run/nzcvm_output"
        output.mkdir(parents=True)
        when = output.stat().st_mtime - 60 * age_minutes
        os.utime(output, (when, when))
        return output

    @property
    def calls_that_change_anything(self) -> list[list[str]]:
        reading = {
            "curl",
            "df",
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
