"""The process behind one run: wait for a place, generate the model, zip it.

``runs.start`` starts it with the run's folder. ``runs`` describes that folder.
"""

import fcntl
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO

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
        If the engine fails, takes too long or writes nothing.
    """
    limit = os.environ.get("NZCVM_RUN_LIMIT_SECONDS", "7200")
    command = ["generate_3d_model", str(config), "--out-dir", str(output)]
    command += ["--output-format", "HDF5", "--np", "2"]
    # timeout also ends the processes that the engine starts.
    ended = subprocess.run(["timeout", "--kill-after=10", limit, *command], check=False)
    if ended.returncode in (124, 137):
        raise RuntimeError(f"The engine was stopped (limit: {limit} s).")
    if ended.returncode:
        raise RuntimeError(f"The engine ended with status {ended.returncode}.")
    if not any(output.iterdir()):
        raise RuntimeError("The engine wrote no files.")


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
