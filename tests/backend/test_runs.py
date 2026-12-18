"""Check runs from the request to the download, with a stand-in for the engine.

The processes, locks, zips and HTTP answers are real, and so is the preview of
each request. Only the engine's command, ``nzcvm``, is replaced, by a script that
does what ``behaviour`` says. The requests are for profiles, whose output is a
table that the script can write. The last tests use the real engine.
"""

import io
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from nzcvm_webapp.nzcvm_webapp_backend import app as backend
from nzcvm_webapp.nzcvm_webapp_backend import runs as run_records
from nzcvm_webapp.nzcvm_webapp_backend import settings
from tests.backend.requests_for_tests import (
    small_emod3d,
    small_general,
    small_profiles,
    small_sw4,
)

# Two profiles of 11 samples.
REQUEST = small_profiles()
ROWS = 22
ENGINE = """\
#!/bin/sh
# nzcvm generate CONFIG OUTPUT --format csv --n-threads N
test "$1 $4 $5 $6" = "generate --format csv --n-threads" || exit 9
grep -q 'type = "borehole"' "$2" || exit 9
echo "$@" >> {control}/calls
hold() { while test -e {control}/hold; do sleep 0.1; done; }
case "$(cat {control}/behaviour)" in
    work) cp {control}/whole.csv "$3" ;;
    hold) hold; cp {control}/whole.csv "$3" ;;
    # The real one has threads, and may start processes of its own.
    hold_with_helpers) hold & hold & hold ;;
    lose_rows) cp {control}/partial.csv "$3" ;;
    bloat) cp {control}/bloated.csv "$3" ;;
    fail) exit 1 ;;
    nothing) ;;
esac
"""


class Runs:
    """The app with a scratch folder and a stand-in engine of its own."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch, data: Path):
        self.client: FlaskClient = backend.app.test_client()
        self.scratch = folder / "scratch"
        self.scratch.mkdir()
        self.control = folder / "control"
        self.control.mkdir()
        self.engine_does("work")
        self.write_table("whole.csv", ROWS, "500")
        self.write_table("partial.csv", ROWS - 12, "500")
        self.write_table("bloated.csv", ROWS, "5" * 1000)
        commands = folder / "bin"
        commands.mkdir()
        engine = commands / "nzcvm"
        engine.write_text(ENGINE.replace("{control}", str(self.control)))
        engine.chmod(0o755)
        monkeypatch.setenv("PATH", f"{commands}:{os.environ['PATH']}")
        monkeypatch.setenv("NZCVM_SCRATCH_DIR", str(self.scratch))
        monkeypatch.setenv("NZCVM_DATA_ROOT", str(data))
        monkeypatch.setenv("NZCVM_DATA_TAG", "v0.test")

    def engine_does(self, behaviour: str) -> None:
        """Choose what the next runs do. Those that hold wait for ``let_go``."""
        (self.control / "behaviour").write_text(behaviour)
        if behaviour.startswith("hold"):
            (self.control / "hold").touch()

    def write_table(self, name: str, rows: int, value: str) -> None:
        """Write profiles as the engine does: a header, then a row for each sample."""
        lines = [
            "grid,site,i,j,k,vs",
            *[f"boreholes,AAA,0,0,{k},{value}" for k in range(rows)],
        ]
        (self.control / name).write_text("\n".join(lines) + "\n")

    def let_go(self) -> None:
        (self.control / "hold").unlink(missing_ok=True)

    def engine_calls(self) -> list[str]:
        calls = self.control / "calls"
        return calls.read_text().splitlines() if calls.exists() else []

    def start(self, body: dict | None = None) -> str:
        response = self.client.post("/api/runs", json=body or REQUEST)
        assert response.status_code == 202, response.text
        return response.get_json()["id"]

    def state(self, run_id: str) -> str:
        response = self.client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        return response.get_json()["state"]

    def wait_for(self, run_id: str, *states: str, timeout: float = 15) -> str:
        deadline = time.monotonic() + timeout
        while (state := self.state(run_id)) not in states:
            assert time.monotonic() < deadline, f"still {state}, not {states}"
            time.sleep(0.05)
        # A run is done as soon as its zip is there, a moment before its
        # process has tidied up and gone.
        while state in ("done", "failed") and not run_records.has_ended(
            self.scratch / run_id
        ):
            assert time.monotonic() < deadline, "the run's process is still there"
            time.sleep(0.05)
        return state

    def has_output_folder(self, run_id: str) -> bool:
        """What the installer looks for before it replaces a release."""
        return (self.scratch / run_id / "nzcvm_output").exists()

    def run_folders(self) -> list[str]:
        return sorted(path.name for path in self.scratch.iterdir() if path.is_dir())

    def reason(self, run_id: str) -> str:
        return (self.scratch / run_id / "failed").read_text()

    def unzipped(self, run_id: str) -> zipfile.ZipFile:
        response = self.client.get(f"/api/runs/{run_id}/download")
        assert response.status_code == 200
        return zipfile.ZipFile(io.BytesIO(response.data))


@pytest.fixture
def runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data_root: Path):
    running = Runs(tmp_path, monkeypatch, data_root)
    yield running
    running.let_go()
    subprocess.run(["pkill", "-f", str(tmp_path)], check=False)


def folder_bytes(folder: Path) -> int:
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


def test_request_returns_at_once_and_the_model_follows(runs: Runs):
    runs.engine_does("hold")
    before = time.monotonic()
    run_id = runs.start()
    assert time.monotonic() - before < 2
    runs.wait_for(run_id, "running")
    runs.let_go()
    runs.wait_for(run_id, "done")
    response = runs.client.get(f"/api/runs/{run_id}/download")
    assert response.status_code == 200
    assert response.mimetype == "application/zip"
    assert response.headers["Cache-Control"] == "no-store"
    name = re.search(r"filename=(\S+)", response.headers["Content-Disposition"])
    assert re.fullmatch(r"nzcvm_profiles_\d{4}-\d\d-\d\dT\d\d-\d\d-\d\dZ\.zip", name[1])
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        assert sorted(archive.namelist()) == ["nzcvm.toml", "profiles.csv"]
        # LZMA, which the app used once, cannot be opened with unzip.
        assert {i.compress_type for i in archive.infolist()} == {zipfile.ZIP_DEFLATED}


def test_zip_holds_the_model_and_the_users_config(runs: Runs, data_root: Path):
    run_id = runs.start()
    runs.wait_for(run_id, "done")
    with runs.unzipped(run_id) as archive:
        config = archive.read("nzcvm.toml").decode()
        assert archive.read("profiles.csv") == (runs.control / "whole.csv").read_bytes()
    assert 'model_path = "./models"' in config
    assert str(data_root) not in config
    assert "v0.test" in config


def test_engine_runs_a_config_with_the_data_folders_paths(runs: Runs, data_root: Path):
    run_id = runs.start()
    runs.wait_for(run_id, "done")
    engine_config = (runs.scratch / run_id / "engine.toml").read_text()
    assert f'surface = "{data_root}/resources/dem.zarr"' in engine_config
    (call,) = runs.engine_calls()
    assert call.split()[1] == str(runs.scratch / run_id / "engine.toml")
    assert call.split()[2] == str(runs.scratch / run_id / "nzcvm_output/profiles.csv")


def test_engine_gets_the_thread_count(runs: Runs, monkeypatch: pytest.MonkeyPatch):
    runs.wait_for(runs.start(), "done")
    monkeypatch.setenv("NZCVM_THREADS", "3")
    runs.wait_for(runs.start(), "done")
    first, second = runs.engine_calls()
    assert first.endswith("--n-threads 8")
    assert second.endswith("--n-threads 3")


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


def test_waiting_runs_start_in_the_order_of_their_arrival(
    runs: Runs, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("NZCVM_MAX_RUNS", "1")
    runs.engine_does("hold")
    arrived = [runs.start() for _ in range(6)]
    runs.wait_for(arrived[0], "running")
    time.sleep(1.5)
    assert [runs.state(run_id) for run_id in arrived[1:]] == ["queued"] * 5
    runs.let_go()
    for run_id in arrived:
        runs.wait_for(run_id, "done", timeout=30)
    started = [call.split()[1].split("/")[-2] for call in runs.engine_calls()]
    assert started == arrived


def test_eleventh_waiting_run_is_refused(runs: Runs, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NZCVM_MAX_RUNS", "1")
    runs.engine_does("hold")
    working = runs.start()
    runs.wait_for(working, "running")
    waiting = [runs.start() for _ in range(10)]
    refused = runs.client.post("/api/runs", json=REQUEST)
    assert refused.status_code == 503
    assert refused.get_json() == {
        "error": "The site is busy. Try again in a few minutes."
    }
    assert runs.run_folders() == sorted([working, *waiting])
    runs.let_go()
    for run_id in (working, *waiting):
        runs.wait_for(run_id, "done", timeout=60)
    # With nothing waiting, there is room again.
    runs.wait_for(runs.start(), "done")


def test_burst_fills_both_places_and_all_ten_waiting_ones(runs: Runs):
    """None of them has started when the last one arrives."""
    runs.engine_does("hold")
    with ThreadPoolExecutor(13) as pool:
        answers = list(
            pool.map(
                lambda _: backend.app.test_client().post("/api/runs", json=REQUEST),
                range(13),
            )
        )
    assert sorted(answer.status_code for answer in answers) == [202] * 12 + [503]
    accepted = [a.get_json()["id"] for a in answers if a.status_code == 202]
    deadline = time.monotonic() + 30
    while (states := [runs.state(run_id) for run_id in accepted]).count("running") < 2:
        assert time.monotonic() < deadline, states
        time.sleep(0.1)
    time.sleep(1.5)
    states = [runs.state(run_id) for run_id in accepted]
    assert (states.count("running"), states.count("queued")) == (2, 10)


def test_run_process_does_not_load_the_engines_library():
    """Ten of them may wait at once, and each would take a second and much memory."""
    names = "('nzcvm', 'xarray', 'dask', 'zarr', 'pandas', 'scipy')"
    loaded = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import nzcvm_webapp.nzcvm_webapp_backend.run_model;"
                f"print(*(name for name in {names} if name in sys.modules))"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert loaded.stdout.strip() == ""


def reserved_bytes(runs: Runs) -> int:
    """Return what a run of REQUEST reserves in scratch."""
    run_id = runs.start()
    reserved = json.loads((runs.scratch / run_id / "expected.json").read_text())[
        "reserved"
    ]
    runs.wait_for(run_id, "done")
    run_records.remove(runs.scratch / run_id)
    return reserved


def test_oldest_finished_model_makes_room(runs: Runs, monkeypatch: pytest.MonkeyPatch):
    reserved = reserved_bytes(runs)
    first, second = runs.start(), runs.start()
    for run_id in (first, second):
        runs.wait_for(run_id, "done")
    kept = folder_bytes(runs.scratch / first) + folder_bytes(runs.scratch / second)
    # Room for the two that are done and almost for one more.
    monkeypatch.setattr(settings, "MAX_SCRATCH_BYTES", kept + reserved - 1)
    third = runs.start()
    assert runs.run_folders() == sorted([second, third])
    runs.wait_for(third, "done")


def test_run_is_refused_while_unfinished_runs_fill_scratch(
    runs: Runs, monkeypatch: pytest.MonkeyPatch
):
    reserved = reserved_bytes(runs)
    monkeypatch.setattr(settings, "MAX_SCRATCH_BYTES", int(1.5 * reserved))
    runs.engine_does("hold")
    working = runs.start()
    refused = runs.client.post("/api/runs", json=REQUEST)
    assert refused.status_code == 503
    assert refused.get_json() == {
        "error": "The site is busy. Try again in a few minutes."
    }
    assert runs.run_folders() == [working]
    runs.let_go()
    runs.wait_for(working, "done")
    # A finished model is far smaller than what was reserved for it.
    runs.wait_for(runs.start(), "done")


def test_two_requests_at_once_cannot_both_take_the_last_room(
    runs: Runs, monkeypatch: pytest.MonkeyPatch
):
    reserved = reserved_bytes(runs)
    monkeypatch.setattr(settings, "MAX_SCRATCH_BYTES", int(1.5 * reserved))
    runs.engine_does("hold")
    with ThreadPoolExecutor(20) as pool:
        answers = list(
            pool.map(
                lambda _: backend.app.test_client().post("/api/runs", json=REQUEST),
                range(20),
            )
        )
    assert sorted(answer.status_code for answer in answers) == [202] + [503] * 19
    assert len(runs.run_folders()) == 1


def test_two_requests_at_once_cannot_both_take_the_last_waiting_place(
    runs: Runs, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("NZCVM_MAX_RUNS", "1")
    monkeypatch.setattr(settings, "MAX_WAITING", 3)
    runs.engine_does("hold")
    runs.wait_for(runs.start(), "running")
    with ThreadPoolExecutor(20) as pool:
        answers = list(
            pool.map(
                lambda _: backend.app.test_client().post("/api/runs", json=REQUEST),
                range(20),
            )
        )
    assert sorted(answer.status_code for answer in answers) == [202] * 3 + [503] * 17


@pytest.mark.parametrize(
    "ending",
    [
        "engine_fails",
        "no_output",
        "rows_lost",
        "bloated",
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
        "rows_lost": "lose_rows",
        "bloated": "bloat",
    }
    runs.engine_does(behaviours.get(ending, "hold"))
    if ending == "over_the_limit":
        monkeypatch.setenv("NZCVM_RUN_LIMIT_SECONDS", "1")
    run_id = runs.start()
    if ending == "run_process_killed":
        runs.wait_for(run_id, "running")
        kill_run_process(run_id)
    runs.wait_for(run_id, "failed")
    assert runs.client.get(f"/api/runs/{run_id}/download").status_code == 404
    if ending != "run_process_killed":
        assert not runs.has_output_folder(run_id)
        assert runs.reason(run_id).strip().endswith(".")


def test_model_with_other_grids_than_previewed_fails(runs: Runs):
    runs.engine_does("lose_rows")
    run_id = runs.start()
    runs.wait_for(run_id, "failed")
    assert "10" in runs.reason(run_id) and "22" in runs.reason(run_id)


def test_model_larger_than_twice_its_estimate_fails(runs: Runs):
    runs.engine_does("bloat")
    run_id = runs.start()
    runs.wait_for(run_id, "failed")
    assert "MB" in runs.reason(run_id)
    assert folder_bytes(runs.scratch / run_id) < 100_000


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
    engine = f"^/bin/sh .*/nzcvm generate .*{run_id}"
    deadline = time.monotonic() + 5
    while len(processes(engine)) < 3:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    if ending == "engine_killed":
        os.kill(min(processes(engine)), signal.SIGKILL)
    runs.wait_for(run_id, "failed")
    assert processes(f"nzcvm generate .*{run_id}") == []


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


def test_waiting_run_that_died_does_not_hold_the_others_up(
    runs: Runs, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("NZCVM_MAX_RUNS", "1")
    runs.engine_does("hold")
    working = runs.start()
    runs.wait_for(working, "running")
    dead, alive = runs.start(), runs.start()
    kill_run_process(dead)
    runs.let_go()
    runs.wait_for(alive, "done")
    assert runs.state(dead) == "failed"


def test_unknown_run_is_not_found(runs: Runs):
    for address in (str(uuid.uuid4()), "..", "../../etc", "place-0", "admission.lock"):
        assert runs.client.get(f"/api/runs/{address}").status_code == 404
        assert runs.client.get(f"/api/runs/{address}/download").status_code == 404


def test_download_is_not_found_until_the_run_is_done(runs: Runs):
    runs.engine_does("hold")
    run_id = runs.start()
    runs.wait_for(run_id, "running")
    assert runs.client.get(f"/api/runs/{run_id}/download").status_code == 404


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
    assert (runs.scratch / done).exists(), "a finished run is kept for a while"
    monkeypatch.setenv("NZCVM_KEEP_SECONDS", "0")
    runs.start()
    assert not (runs.scratch / done).exists()
    assert not (runs.scratch / failed).exists()
    assert runs.state(running) == "running"
    assert (runs.scratch / kept).exists()


def test_finished_run_is_kept_for_two_hours(runs: Runs):
    younger, older = runs.start(), runs.start()
    for run_id in (younger, older):
        runs.wait_for(run_id, "done")
    now = time.time()
    os.utime(runs.scratch / younger, (now - 7100, now - 7100))
    os.utime(runs.scratch / older, (now - 7300, now - 7300))
    runs.wait_for(runs.start(), "done")
    assert (runs.scratch / younger).exists()
    assert not (runs.scratch / older).exists()


def test_refused_request_starts_nothing(runs: Runs):
    incomplete = {key: value for key, value in REQUEST.items() if key != "depth_m"}
    response = runs.client.post("/api/runs", json=incomplete)
    assert response.status_code == 400
    assert response.get_json()["field"] == "depth_m"
    assert runs.run_folders() == []
    assert runs.engine_calls() == []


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
    assert runs.run_folders() == []


@pytest.fixture
def real_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data_root: Path):
    """The app with a scratch folder of its own and the real engine."""
    running = Runs(tmp_path, monkeypatch, data_root)
    (tmp_path / "bin" / "nzcvm").unlink()
    monkeypatch.setenv("NZCVM_THREADS", "2")
    yield running
    subprocess.run(["pkill", "-f", str(tmp_path)], check=False)


@pytest.mark.parametrize(
    "body, files",
    [
        (small_general("hdf5"), ["model.h5"]),
        (small_general("zarr"), ["model.zarr/zarr.json"]),
        (
            small_emod3d(),
            ["emod3d/rho3dfile.d", "emod3d/vp3dfile.p", "emod3d/vs3dfile.s"],
        ),
        (small_sw4(), ["model.sfile"]),
        (small_profiles(), ["profiles.csv"]),
    ],
    ids=["hdf5", "zarr", "emod3d", "sfile", "csv"],
)
def test_real_engine_delivers_each_kind_of_output(
    real_runs: Runs, body: dict, files: list[str]
):
    run_id = real_runs.start(body)
    state = real_runs.wait_for(run_id, "done", "failed", timeout=120)
    assert state == "done", real_runs.reason(run_id)
    with real_runs.unzipped(run_id) as archive:
        names = archive.namelist()
        assert "nzcvm.toml" in names
        for name in files:
            assert name in names
            assert archive.getinfo(name).file_size > 0
        assert archive.testzip() is None
