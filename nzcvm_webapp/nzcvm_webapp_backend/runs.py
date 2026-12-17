"""Runs of the engine that go on after the request that started them.

A model can take much longer than a proxy waits for an answer, so a request only
starts a run, and the page asks for its state until the model is ready.

Everything about a run is in its own folder, ``<scratch>/<id>/``, because the
server's worker processes share nothing else:

- ``nzcvm.cfg``: what was asked for
- ``lock``: held by the process behind the run until it ends, however it ends
- ``started``: there once the run has a place and the engine is working
- ``nzcvm_output/``: there from the request until the run ends. The installer
  looks for it, so that it does not cut a run short.
- ``nzcvm_output.zip`` or ``failed``: there when the run has ended
"""

import contextlib
import fcntl
import logging
import os
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from nzcvm_webapp.nzcvm_webapp_backend import helpers

logger = logging.getLogger(__name__)

OUTPUT = "nzcvm_output"
ZIP = "nzcvm_output.zip"
REPO_ROOT = Path(__file__).parents[2]


def scratch_dir() -> Path:
    """Return the folder that holds the runs."""
    return Path(os.environ.get("NZCVM_SCRATCH_DIR", "/tmp/nzcvm_runs"))


def start(config: dict[str, str | float | int]) -> str:
    """Start a run in a process of its own.

    Parameters
    ----------
    config : dict[str, str | float | int]
        The contents of the engine's configuration file.

    Returns
    -------
    str
        The run's ID.
    """
    remove_old()
    run_id = str(uuid.uuid4())
    folder = scratch_dir() / run_id
    (folder / OUTPUT).mkdir(parents=True)
    helpers.create_config_file(config, folder)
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
        gone = _process_is_gone(folder)
    except FileNotFoundError:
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
        A name with the time of the request, in UTC.
    """
    requested = (scratch_dir() / run_id / "nzcvm.cfg").stat().st_mtime
    time_text = datetime.fromtimestamp(requested, timezone.utc)
    return f"nzcvm_output_{time_text:%Y-%m-%dT%H-%M-%SZ}.zip"


def remove_old() -> None:
    """Remove the runs that ended long ago."""
    keep = float(os.environ.get("NZCVM_KEEP_SECONDS", "86400"))
    for lock in scratch_dir().glob("*/lock"):
        folder = lock.parent
        # Another request may be removing the same run at this moment.
        with contextlib.suppress(FileNotFoundError):
            # The folder was last changed when the run ended.
            if _process_is_gone(folder) and time.time() - folder.stat().st_mtime > keep:
                logger.info("Removing run %s", folder.name)
                shutil.rmtree(folder, ignore_errors=True)


def _ending(folder: Path) -> str | None:
    """Return how a run ended, as far as its folder says."""
    if (folder / ZIP).exists():
        return "done"
    if (folder / "failed").exists():
        return "failed"
    return None


def _process_is_gone(folder: Path) -> bool:
    """Tell whether the process behind a run has ended."""
    with open(folder / "lock") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True
