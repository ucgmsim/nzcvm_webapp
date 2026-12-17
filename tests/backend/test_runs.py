"""Check runs from the request to the download, with a stand-in for the engine.

The processes, locks, zips and HTTP answers are real. Only the engine's command,
``generate_3d_model``, is replaced, by a script that does what ``behaviour`` says.
"""

import io
import os
import re
import signal
import subprocess
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import h5py
import pytest
from flask.testing import FlaskClient

from nzcvm_webapp.nzcvm_webapp_backend import app as backend
from nzcvm_webapp.nzcvm_webapp_backend import runs as run_records

REQUEST = {
    "CALL_TYPE": "GENERATE_VELOCITY_MOD",
    "MODEL_VERSION": "2.09",
    "ORIGIN_LAT": -43.4776,
    "ORIGIN_LON": 172.687,
    "ORIGIN_ROT": 23.0,
    "EXTENT_X": 20,
    "EXTENT_Y": 20,
    "EXTENT_ZMAX": 10.0,
    "EXTENT_ZMIN": 0.0,
    "EXTENT_Z_SPACING": 0.4,
    "EXTENT_LATLON_SPACING": 0.4,
    "MIN_VS": 0.5,
    "TOPO_TYPE": "SQUASHED_TAPERED",
}
ENGINE = """\
#!/bin/sh
# generate_3d_model CONFIG --out-dir DIR --output-format HDF5 --np 2
grep -q MODEL_VERSION=2.09 "$1" || exit 9
test "$2 $4 $5 $6 $7" = "--out-dir --output-format HDF5 --np 2" || exit 9
hold() { while test -e {control}/hold; do sleep 0.1; done; }
case "$(cat {control}/behaviour)" in
    work) cp {control}/whole.h5 "$3/velocity_model.h5" ;;
    hold) hold; cp {control}/whole.h5 "$3/velocity_model.h5" ;;
    # The real one starts processes of its own.
    hold_with_helpers) hold & hold & hold ;;
    lose_slices) cp {control}/partial.h5 "$3/velocity_model.h5" ;;
    fail) exit 1 ;;
    nothing) ;;
esac
"""


class Runs:
    """The app with a scratch folder and a stand-in engine of its own."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch):
        self.client: FlaskClient = backend.app.test_client()
        self.scratch = folder / "scratch"
        self.scratch.mkdir()
        self.control = folder / "control"
        self.control.mkdir()
        self.engine_does("work")
        self.write_model("whole.h5", slices_written=5)
        self.write_model("partial.h5", slices_written=4)
        commands = folder / "bin"
        commands.mkdir()
        engine = commands / "generate_3d_model"
        engine.write_text(ENGINE.replace("{control}", str(self.control)))
        engine.chmod(0o755)
        monkeypatch.setenv("PATH", f"{commands}:{os.environ['PATH']}")
        monkeypatch.setenv("NZCVM_SCRATCH_DIR", str(self.scratch))

    def engine_does(self, behaviour: str) -> None:
        """Choose what the next runs do. Those that hold wait for ``let_go``."""
        (self.control / "behaviour").write_text(behaviour)
        if behaviour.startswith("hold"):
            (self.control / "hold").touch()

    def write_model(self, name: str, slices_written: int) -> None:
        """Write a model of 5 slices as the engine does: zeros until written."""
        with h5py.File(self.control / name, "w") as model:
            rho = model.create_dataset("properties/rho", (3, 5, 4), dtype="f4")
            rho[:, :slices_written, :] = 2.7

    def let_go(self) -> None:
        (self.control / "hold").unlink(missing_ok=True)

    def start(self) -> str:
        response = self.client.post("/run-nzcvm/start", json=REQUEST)
        assert response.status_code == 202, response.text
        return response.get_json()["id"]

    def state(self, run_id: str) -> str:
        response = self.client.get(f"/run-nzcvm/{run_id}")
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        return response.get_json()["state"]

    def wait_for(self, run_id: str, *states: str, timeout: float = 15) -> str:
        deadline = time.monotonic() + timeout
        while (state := self.state(run_id)) not in states:
            assert time.monotonic() < deadline, f"still {state}, not {states}"
            time.sleep(0.05)
        return state

    def has_output_folder(self, run_id: str) -> bool:
        """What the installer looks for before it replaces a release."""
        return (self.scratch / run_id / "nzcvm_output").exists()


@pytest.fixture
def runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    running = Runs(tmp_path, monkeypatch)
    yield running
    running.let_go()
    subprocess.run(["pkill", "-f", str(tmp_path)], check=False)


def test_request_returns_at_once_and_the_model_follows(runs: Runs):
    runs.engine_does("hold")
    before = time.monotonic()
    run_id = runs.start()
    assert time.monotonic() - before < 2
    runs.wait_for(run_id, "running")
    runs.let_go()
    runs.wait_for(run_id, "done")
    response = runs.client.get(f"/run-nzcvm/{run_id}/download")
    assert response.status_code == 200
    assert response.mimetype == "application/zip"
    assert response.headers["Cache-Control"] == "no-store"
    name = re.search(r"filename=(\S+)", response.headers["Content-Disposition"])
    assert re.fullmatch(r"nzcvm_output_\d{4}-\d\d-\d\dT\d\d-\d\d-\d\dZ\.zip", name[1])
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        assert sorted(archive.namelist()) == ["nzcvm.cfg", "velocity_model.h5"]
        assert b"ORIGIN_LAT=-43.4776" in archive.read("nzcvm.cfg")
        # LZMA, which the app used before, cannot be opened with unzip.
        assert {i.compress_type for i in archive.infolist()} == {zipfile.ZIP_DEFLATED}


def test_old_address_still_answers_with_the_model(runs: Runs):
    """Pages from before release 20261219 stay open or in caches, for a while."""
    response = runs.client.post("/run-nzcvm", json=REQUEST)
    assert response.status_code == 200
    # What the old page looks for before it saves the answer.
    assert "application/zip" in response.headers["Content-Type"]
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        assert "velocity_model.h5" in archive.namelist()


def test_old_address_reports_a_failure(runs: Runs):
    runs.engine_does("fail")
    response = runs.client.post("/run-nzcvm", json=REQUEST)
    assert response.status_code == 500
    assert response.is_json


def test_third_run_waits_for_a_place(runs: Runs):
    runs.engine_does("hold")
    first_two = [runs.start(), runs.start()]
    for run_id in first_two:
        runs.wait_for(run_id, "running")
    third = runs.start()
    time.sleep(1.5)  # longer than a run waits between looks for a place
    assert runs.state(third) == "queued"
    assert runs.has_output_folder(third)
    runs.let_go()
    for run_id in (*first_two, third):
        runs.wait_for(run_id, "done")


@pytest.mark.parametrize(
    "ending",
    [
        "engine_fails",
        "no_output",
        "slices_lost",
        "over_the_limit",
        "run_process_killed",
    ],
)
def test_run_that_dies_is_reported(
    runs: Runs, monkeypatch: pytest.MonkeyPatch, ending: str
):
    behaviours = {
        "engine_fails": "fail",
        "no_output": "nothing",
        "slices_lost": "lose_slices",
    }
    runs.engine_does(behaviours.get(ending, "hold"))
    if ending == "over_the_limit":
        monkeypatch.setenv("NZCVM_RUN_LIMIT_SECONDS", "1")
    run_id = runs.start()
    if ending == "run_process_killed":
        runs.wait_for(run_id, "running")
        kill_run_process(run_id)
    runs.wait_for(run_id, "failed")
    assert runs.client.get(f"/run-nzcvm/{run_id}/download").status_code == 404
    if ending != "run_process_killed":
        assert not runs.has_output_folder(run_id)


def processes(pattern: str) -> list[int]:
    found = subprocess.run(
        ["pgrep", "-f", pattern], check=False, capture_output=True, text=True
    )
    return [int(pid) for pid in found.stdout.split()]


def kill_run_process(run_id: str) -> None:
    (pid,) = processes(f"run_model .*{run_id}")
    os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize("ending", ["engine_killed", "over_the_limit"])
def test_engine_leaves_no_process_behind(
    runs: Runs, monkeypatch: pytest.MonkeyPatch, ending: str
):
    """As when memory runs out: what is left over would keep its share of it."""
    if ending == "over_the_limit":
        monkeypatch.setenv("NZCVM_RUN_LIMIT_SECONDS", "1")
    runs.engine_does("hold_with_helpers")
    run_id = runs.start()
    runs.wait_for(run_id, "running")
    engine = f"^/bin/sh .*/generate_3d_model .*{run_id}"
    deadline = time.monotonic() + 5
    while len(processes(engine)) < 3:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    if ending == "engine_killed":
        os.kill(min(processes(engine)), signal.SIGKILL)
    runs.wait_for(run_id, "failed")
    assert processes(f"generate_3d_model .*{run_id}") == []


def test_old_requests_leave_room_for_others(
    runs: Runs, monkeypatch: pytest.MonkeyPatch
):
    """Each of them holds a thread for as long as its model takes."""
    monkeypatch.setattr(backend, "old_requests", threading.BoundedSemaphore(2))
    runs.engine_does("hold")
    with ThreadPoolExecutor(2) as pool:
        waiting = [
            pool.submit(backend.app.test_client().post, "/run-nzcvm", json=REQUEST)
            for _ in range(2)
        ]
        deadline = time.monotonic() + 5
        while len(list(runs.scratch.glob("*/started"))) < 2:
            assert time.monotonic() < deadline
            time.sleep(0.05)
        refused = runs.client.post("/run-nzcvm", json=REQUEST)
        runs.let_go()
        assert [job.result().status_code for job in waiting] == [200, 200]
    assert refused.status_code == 503
    assert "run-nzcvm/start" in refused.text
    assert len(list(runs.scratch.glob("*/nzcvm.cfg"))) == 2
    assert runs.client.post("/run-nzcvm", json=REQUEST).status_code == 200


def test_run_that_waited_long_looks_new_when_it_starts(runs: Runs):
    """The installer takes an output folder older than two hours for a leftover."""
    runs.engine_does("hold")
    working = [runs.start(), runs.start()]
    for run_id in working:
        runs.wait_for(run_id, "running")
    waited = runs.start()
    output = runs.scratch / waited / "nzcvm_output"
    os.utime(output, (0, 0))
    for run_id in working:
        kill_run_process(run_id)
    runs.wait_for(waited, "running")
    assert time.time() - output.stat().st_mtime < 60


def test_dead_run_gives_its_place_back(runs: Runs, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NZCVM_MAX_RUNS", "1")
    runs.engine_does("hold")
    dead = runs.start()
    runs.wait_for(dead, "running")
    waiting = runs.start()
    kill_run_process(dead)
    runs.let_go()
    runs.wait_for(waiting, "done")


def test_unknown_run_is_not_found(runs: Runs):
    for address in (str(uuid.uuid4()), "..", "../../etc", "place-0"):
        assert runs.client.get(f"/run-nzcvm/{address}").status_code == 404
        assert runs.client.get(f"/run-nzcvm/{address}/download").status_code == 404


def test_download_is_not_found_until_the_run_is_done(runs: Runs):
    runs.engine_does("hold")
    run_id = runs.start()
    runs.wait_for(run_id, "running")
    assert runs.client.get(f"/run-nzcvm/{run_id}/download").status_code == 404


def test_output_folder_exists_only_while_a_run_is_unfinished(runs: Runs):
    runs.engine_does("hold")
    run_id = runs.start()
    assert runs.has_output_folder(run_id)
    runs.wait_for(run_id, "running")
    assert runs.has_output_folder(run_id)
    runs.let_go()
    runs.wait_for(run_id, "done")
    deadline = time.monotonic() + 5
    while runs.has_output_folder(run_id):
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_old_finished_runs_are_removed(runs: Runs, monkeypatch: pytest.MonkeyPatch):
    done = runs.start()
    runs.wait_for(done, "done")
    runs.engine_does("fail")
    failed = runs.start()
    runs.wait_for(failed, "failed")
    runs.engine_does("hold")
    running = runs.start()
    runs.wait_for(running, "running")
    kept = runs.start()
    assert (runs.scratch / done).exists(), "a finished run is kept for a day"
    monkeypatch.setenv("NZCVM_KEEP_SECONDS", "0")
    runs.start()
    assert not (runs.scratch / done).exists()
    assert not (runs.scratch / failed).exists()
    assert runs.state(running) == "running"
    assert (runs.scratch / kept).exists()


def test_missing_field_is_refused(runs: Runs):
    incomplete = {key: value for key, value in REQUEST.items() if key != "EXTENT_X"}
    for address in ("/run-nzcvm/start", "/run-nzcvm"):
        response = runs.client.post(address, json=incomplete)
        assert response.status_code == 400
        assert "EXTENT_X" in response.text
    assert list(runs.scratch.iterdir()) == []


def test_requests_at_the_same_moment_can_clear_the_same_old_runs(
    runs: Runs, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("NZCVM_KEEP_SECONDS", "0")
    for number in range(300):
        old = runs.scratch / f"old-{number}"
        old.mkdir()
        (old / "lock").touch()
        (old / "nzcvm_output.zip").touch()
    with ThreadPoolExecutor(4) as pool:
        cleared = [pool.submit(run_records.remove_old) for _ in range(4)]
        assert [job.result() for job in cleared] == [None] * 4
    assert list(runs.scratch.iterdir()) == []
