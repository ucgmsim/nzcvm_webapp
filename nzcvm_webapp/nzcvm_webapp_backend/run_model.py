"""The process behind one run: wait for a place, generate the model, zip it.

``runs.start`` starts it with the run's folder. ``runs`` describes that folder.
"""

import contextlib
import fcntl
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO

import h5py

from nzcvm_webapp.nzcvm_webapp_backend import helpers, runs

logger = logging.getLogger("nzcvm_run")


def take_place() -> TextIO:
    """Wait until fewer than NZCVM_MAX_RUNS other runs are working.

    Returns
    -------
    TextIO
        A locked file. Closing it gives the place to another run, and so does
        the end of this process, however it ends.
    """
    number = int(os.environ.get("NZCVM_MAX_RUNS", "2"))
    while True:
        for index in range(number):
            # Held open on purpose, until the run has ended.
            place = open(runs.scratch_dir() / f"place-{index}", "w")  # noqa: SIM115
            try:
                fcntl.flock(place, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                place.close()
            else:
                return place
        time.sleep(1)


def generate(config: Path, output: Path) -> None:
    """Generate the model with the engine's own command.

    Parameters
    ----------
    config : Path
        The engine's configuration file.
    output : Path
        The folder for the model's files.

    Raises
    ------
    RuntimeError
        If the engine fails, takes too long or does not write a whole model.
    """
    limit = os.environ.get("NZCVM_RUN_LIMIT_SECONDS", "7200")
    command = ["generate_3d_model", str(config), "--out-dir", str(output)]
    command += ["--output-format", "HDF5", "--np", "2"]
    engine = subprocess.Popen(
        ["timeout", "--kill-after=10", limit, *command], process_group=0
    )
    status = engine.wait()
    # The engine starts processes of its own. If it was killed, for example
    # because memory ran out, they would wait for ever and keep their memory.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(engine.pid, signal.SIGKILL)
    if status in (124, 137):
        raise RuntimeError(f"The engine was stopped (limit: {limit} s).")
    if status:
        raise RuntimeError(f"The engine ended with status {status}.")
    check_complete(output / "velocity_model.h5")


def check_complete(model: Path) -> None:
    """Check that the engine wrote every slice of a model.

    One of its processes writes the slices, and it does not notice if that one
    dies near the end. Slices that were not written are zero.

    Parameters
    ----------
    model : Path
        The model's file.

    Raises
    ------
    RuntimeError
        If the file or a part of it is missing.
    """
    if not model.exists():
        raise RuntimeError("The engine wrote no model.")
    with h5py.File(model) as opened:
        # Ground, and water, have a density everywhere at the deepest level.
        deepest = opened["properties/rho"][-1]
    if not deepest.all():
        raise RuntimeError("The engine did not write the whole model.")


def run(folder: Path) -> None:
    """Carry out one run, and leave its zip or the reason why there is none.

    Parameters
    ----------
    folder : Path
        The run's folder.
    """
    config, output = folder / "nzcvm.cfg", folder / runs.OUTPUT
    try:
        with take_place():
            (folder / "started").touch()
            # The installer takes an old output folder for a leftover, and this
            # run may have waited for hours.
            output.touch()
            generate(config, output)
            shutil.copy(config, output)
            partial = folder / f"{runs.ZIP}.partial"
            helpers.zip_output_files(output, partial)
            # In one step, so that a zip that exists is complete.
            partial.rename(folder / runs.ZIP)
        logger.info("Run %s is done", folder.name)
    except (OSError, RuntimeError) as error:
        logger.error("Run %s failed: %s", folder.name, error)
        (folder / "failed").write_text(f"{error}\n")
    finally:
        shutil.rmtree(output, ignore_errors=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run(Path(sys.argv[1]))
