"""What the backend's tests share."""

import fcntl
import subprocess
from pathlib import Path

import pytest

SYNTHETIC_DATA = Path(__file__).parents[1] / "synthetic_data.sh"


@pytest.fixture(scope="session")
def data_root(tmp_path_factory: pytest.TempPathFactory, worker_id: str) -> Path:
    """Return a small data folder for the engine, built once for a whole run."""
    shared = tmp_path_factory.getbasetemp()
    if worker_id != "master":
        # Each worker has a folder of its own inside the one they share.
        shared = shared.parent
    folder = shared / "nzcvm-test-data"
    with open(shared / "nzcvm-test-data.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not folder.exists():
            subprocess.run([SYNTHETIC_DATA, folder], check=True, capture_output=True)
    return folder
