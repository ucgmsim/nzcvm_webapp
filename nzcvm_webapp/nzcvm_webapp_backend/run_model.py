"""The process behind one run: wait for a place, generate the model, zip it.

``runs.start`` starts it with the run's folder. ``runs`` describes that folder.
"""

import contextlib
import fcntl
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, TextIO

from nzcvm_webapp.nzcvm_webapp_backend import helpers, model_output, runs
from nzcvm_webapp.nzcvm_webapp_backend.model_request import ENGINE_FORMATS

logger = logging.getLogger("nzcvm_run")

# How long a run waits between two looks for a place.
LOOK_SECONDS = 0.5


def take_place(folder: Path) -> TextIO:
    """Wait until fewer than NZCVM_MAX_RUNS other runs are working.

    A run takes a free place only when no run that arrived before it is still
    waiting, so the runs start in the order of their arrival.

    Parameters
    ----------
    folder : Path
        The run's folder.

    Returns
    -------
    TextIO
        A locked file. Closing it gives the place to another run, and so does
        the end of this process, however it ends.
    """
    number = int(os.environ.get("NZCVM_MAX_RUNS", "2"))
    arrived = int((folder / "number").read_text())
    while True:
        if not runs.waiting(before=arrived):
            for index in range(number):
                # Held open on purpose, until the run has ended.
                place = open(runs.scratch_dir() / f"place-{index}", "w")  # noqa: SIM115
                try:
                    fcntl.flock(place, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    place.close()
                else:
                    return place
        time.sleep(LOOK_SECONDS)


def generate(folder: Path, expected: dict[str, Any]) -> None:
    """Generate the model with the engine's own command.

    Parameters
    ----------
    folder : Path
        The run's folder.
    expected : dict[str, Any]
        What the model will be, as ``runs.start`` wrote it.

    Raises
    ------
    RuntimeError
        If the engine fails, takes too long or does not write the model that
        was asked for.
    """
    limit = os.environ.get("NZCVM_RUN_LIMIT_SECONDS", "1800")
    output = folder / runs.OUTPUT / expected["output"]
    command = ["nzcvm", "generate", str(folder / "engine.toml"), str(output)]
    command += ["--format", ENGINE_FORMATS[expected["format"]]]
    command += ["--n-threads", os.environ.get("NZCVM_THREADS", "8")]
    engine = subprocess.Popen(
        ["timeout", "--kill-after=10", limit, *command], process_group=0
    )
    status = engine.wait()
    # If the engine was killed, for example because memory ran out, what it
    # started would wait for ever and keep its memory.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(engine.pid, signal.SIGKILL)
    if status in (124, 137):
        raise RuntimeError(f"The engine was stopped (limit: {limit} s).")
    if status:
        raise RuntimeError(f"The engine ended with status {status}.")
    check(output, expected)


def check(output: Path, expected: dict[str, Any]) -> None:
    """Check that the engine wrote the model that was asked for.

    Parameters
    ----------
    output : Path
        The engine's output.
    expected : dict[str, Any]
        The model's format, grids, points and size, as previewed.

    Raises
    ------
    RuntimeError
        If the output is missing, has other grids, or is far larger than the
        room that was reserved for it.
    """
    if not output.exists():
        raise RuntimeError("The engine wrote no model.")
    try:
        written = model_output.describe(output, expected["format"])
    except ValueError as error:
        raise RuntimeError(
            f"The engine did not write a whole model. {error}"
        ) from error
    if written.points != expected["points"]:
        raise RuntimeError(
            f"The model has {written.points} points, not the {expected['points']} "
            "that were asked for."
        )
    if written.grids is not None and written.grids != expected["grids"]:
        raise RuntimeError(
            f"The model's grids are {written.grids}, not {expected['grids']}."
        )
    if written.bytes > 2 * expected["bytes"]:
        raise RuntimeError(
            f"The model is {written.bytes / 1e6:.3g} MB, over twice the "
            f"{expected['bytes'] / 1e6:.3g} MB that were expected."
        )


def run(folder: Path) -> None:
    """Carry out one run, and leave its zip or the reason why there is none.

    Parameters
    ----------
    folder : Path
        The run's folder.
    """
    output = folder / runs.OUTPUT
    try:
        expected = json.loads((folder / "expected.json").read_text())
        with take_place(folder):
            (folder / "started").touch()
            # The installer takes an old output folder for a leftover, and this
            # run may have waited for a long time.
            output.touch()
            generate(folder, expected)
            shutil.copy(folder / "nzcvm.toml", output)
            partial = folder / f"{runs.ZIP}.partial"
            helpers.zip_output_files(output, partial)
            # In one step, so that a zip that exists is complete.
            partial.rename(folder / runs.ZIP)
        logger.info("Run %s is done", folder.name)
    except (OSError, RuntimeError, ValueError) as error:
        logger.error("Run %s failed: %s", folder.name, error)
        (folder / "failed").write_text(f"{error}\n")
        (folder / f"{runs.ZIP}.partial").unlink(missing_ok=True)
    finally:
        shutil.rmtree(output, ignore_errors=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run(Path(sys.argv[1]))
