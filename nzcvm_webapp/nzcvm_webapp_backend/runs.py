"""Runs of the engine that go on after the request that started them.

A model can take longer than a proxy waits for an answer, so a request only
starts a run, and the page asks for its state until the model is ready.
Everything about a run is in its own folder, ``<scratch>/<id>/``, because the
server's worker processes share nothing else:

- ``engine.toml``: the configuration that the engine runs
- ``nzcvm.toml``: the same for the user, with paths that work elsewhere
- ``expected.json``: what the model will be, and the room reserved for it
- ``number``: when the run arrived, which is its turn among those that wait
- ``lock``: held by the process behind the run until it ends, however it ends
- ``started``: there once the run has a place and the engine is working
- ``nzcvm_output/``: there from the request until the run ends. The installer
  looks for it, so that it does not cut a run short.
- ``nzcvm_output.zip`` or ``failed``: there when the run has ended
"""

import contextlib
import fcntl
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import tomli_w

from nzcvm_webapp.nzcvm_webapp_backend import settings

if TYPE_CHECKING:
    from nzcvm_webapp.nzcvm_webapp_backend.model_request import ModelRequest

logger = logging.getLogger(__name__)

OUTPUT = "nzcvm_output"
ZIP = "nzcvm_output.zip"
REPO_ROOT = Path(__file__).parents[2]


class Busy(RuntimeError):  # noqa: N818 # it is an answer to a user, not a fault
    """The site has no room for another run at the moment."""


def scratch_dir() -> Path:
    """Return the folder that holds the runs."""
    return Path(os.environ.get("NZCVM_SCRATCH_DIR", "/tmp/nzcvm_runs"))


def start(request: "ModelRequest") -> str:
    """Start a run in a process of its own.

    Parameters
    ----------
    request : ModelRequest
        What to generate.

    Returns
    -------
    str
        The run's ID.

    Raises
    ------
    Refused
        If the model would be too large or lie outside the tomography.
    Busy
        If too many runs wait, or the scratch folder has no room for the model.
    """
    # Here, and not at the top: the process behind a run imports this module
    # too, and must not load the engine's library, which takes a second and
    # much memory, only to wait for its place.
    from nzcvm_webapp.nzcvm_webapp_backend import preview
    from nzcvm_webapp.nzcvm_webapp_backend.model_request import (
        ENGINE_FORMATS,
        OUTPUT_NAMES,
        build_config,
    )

    seen = preview.preview(request)
    config = build_config(request, settings.data_root())
    # The output and its zip are both there for a moment.
    reserved = 2 * seen.bytes
    scratch_dir().mkdir(parents=True, exist_ok=True)
    with _admission():
        remove_old()
        # Not the runs that wait at this moment: in a burst of requests, none
        # has taken its place yet when the last one arrives.
        if len(unfinished()) >= max_runs() + settings.MAX_WAITING:
            raise Busy("Too many runs are waiting.")
        _make_room(reserved)
        run_id = str(uuid.uuid4())
        folder = scratch_dir() / run_id
        (folder / OUTPUT).mkdir(parents=True)
        (folder / "engine.toml").write_text(tomli_w.dumps(config))
        (folder / "nzcvm.toml").write_text(seen.config)
        expected = {
            "purpose": request.purpose,
            "format": request.format,
            "engine_format": ENGINE_FORMATS[request.format],
            "output": OUTPUT_NAMES[request.format],
            "grids": [[grid["nx"], grid["ny"], grid["nz"]] for grid in seen.grids],
            "points": seen.points,
            "bytes": seen.bytes,
            "reserved": reserved,
        }
        (folder / "expected.json").write_text(json.dumps(expected))
        # Requests are admitted one at a time, so no two have the same moment.
        (folder / "number").write_text(str(time.time_ns()))
        # The new process inherits the lock, and only its end releases it. That
        # tells a run that died from one that is still going.
        lock = os.open(folder / "lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "nzcvm_webapp.nzcvm_webapp_backend.run_model",
                    str(folder),
                ],
                cwd=REPO_ROOT,
                pass_fds=[lock],
                # So that a worker that is restarted does not take its runs along.
                start_new_session=True,
            )
        finally:
            os.close(lock)
    logger.info("Started run %s", run_id)
    return run_id


def state(run_id: str) -> str | None:
    """Return what a run is doing.

    Parameters
    ----------
    run_id : str
        The run's ID.

    Returns
    -------
    str | None
        "queued", "running", "done" or "failed"; None if there is no such run.
    """
    folder = scratch_dir() / run_id
    try:
        gone = has_ended(folder)
    except (FileNotFoundError, NotADirectoryError):
        return None
    # In this order: what a process has left is complete once it is gone.
    ended = _ending(folder)
    if ended or gone:
        return ended or "failed"
    return "running" if (folder / "started").exists() else "queued"


def zip_path(run_id: str) -> Path:
    """Return where a run's zip is, or will be.

    Parameters
    ----------
    run_id : str
        The run's ID.

    Returns
    -------
    Path
        The zip. It exists only if the run is done, and is then complete.
    """
    return scratch_dir() / run_id / ZIP


def download_name(run_id: str) -> str:
    """Return the name that a run's zip gets on the user's computer.

    Parameters
    ----------
    run_id : str
        The run's ID.

    Returns
    -------
    str
        A name with the model's purpose and the time of the request, in UTC.
    """
    expected = scratch_dir() / run_id / "expected.json"
    purpose = json.loads(expected.read_text())["purpose"]
    requested = datetime.fromtimestamp(expected.stat().st_mtime, UTC)
    return f"nzcvm_{purpose}_{requested:%Y-%m-%dT%H-%M-%SZ}.zip"


def max_runs() -> int:
    """Return how many runs may work at once."""
    return int(os.environ.get("NZCVM_MAX_RUNS", "2"))


def unfinished() -> list[Path]:
    """List the runs whose process is alive, working or waiting."""
    folders = []
    for lock in scratch_dir().glob("*/lock"):
        # A run may end, and be removed, while this looks at it.
        with contextlib.suppress(FileNotFoundError):
            if not has_ended(lock.parent):
                folders.append(lock.parent)
    return folders


def waiting(before: int | None = None) -> list[Path]:
    """List the runs that wait for a place.

    Parameters
    ----------
    before : int | None
        If given, list only the runs that arrived before this number.

    Returns
    -------
    list[Path]
        The folders of the runs whose process is alive and has not started.
    """
    folders = []
    for lock in scratch_dir().glob("*/lock"):
        folder = lock.parent
        # A run may end, and be removed, while this looks at it.
        with contextlib.suppress(FileNotFoundError, ValueError):
            if (folder / "started").exists() or has_ended(folder):
                continue
            if before is None or int((folder / "number").read_text()) < before:
                folders.append(folder)
    return folders


def remove(folder: Path) -> None:
    """Remove a run that has ended."""
    logger.info("Removing run %s", folder.name)
    shutil.rmtree(folder, ignore_errors=True)


def remove_old() -> None:
    """Remove the runs that ended long ago."""
    keep = float(os.environ.get("NZCVM_KEEP_SECONDS", "7200"))
    for lock in scratch_dir().glob("*/lock"):
        folder = lock.parent
        # Another request may be removing the same run at this moment.
        with contextlib.suppress(FileNotFoundError):
            # The folder was last changed when the run ended.
            if has_ended(folder) and time.time() - folder.stat().st_mtime > keep:
                remove(folder)


@contextlib.contextmanager
def _admission() -> Iterator[None]:
    """Let one request at a time decide whether there is room for its run."""
    with open(scratch_dir() / "admission.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _make_room(reserved: int) -> None:
    """Remove the oldest finished runs until a new one fits, or refuse it.

    A run that has not ended counts with what was reserved for it, because its
    model is not written yet.
    """
    used = 0
    ended: list[tuple[float, int, Path]] = []
    for lock in scratch_dir().glob("*/lock"):
        folder = lock.parent
        with contextlib.suppress(FileNotFoundError, ValueError, KeyError):
            if has_ended(folder):
                size = sum(
                    path.stat().st_size for path in folder.rglob("*") if path.is_file()
                )
                ended.append((folder.stat().st_mtime, size, folder))
            else:
                size = json.loads((folder / "expected.json").read_text())["reserved"]
            used += size
    ended.sort(key=lambda run: run[0])
    while used + reserved > settings.MAX_SCRATCH_BYTES:
        if not ended:
            raise Busy("The scratch folder has no room for the model.")
        _, size, folder = ended.pop(0)
        remove(folder)
        used -= size


def _ending(folder: Path) -> str | None:
    """Return how a run ended, as far as its folder says."""
    if (folder / ZIP).exists():
        return "done"
    if (folder / "failed").exists():
        return "failed"
    return None


def has_ended(folder: Path) -> bool:
    """Tell whether the process behind a run has ended."""
    with open(folder / "lock") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True
