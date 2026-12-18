"""Replace the previous release, and fail in every way we can."""

import os
import pty
import subprocess
import time
from collections.abc import Callable

import pytest
from conftest import (
    BACKEND_ID,
    FRONTEND_ID,
    NEW,
    NEW_UNIT,
    PREVIOUS,
    PREVIOUS_ID,
    PREVIOUS_UNIT,
    RELEASE_ID,
    SERVICE,
    Mantle,
)

DATA = NEW["NZCVM_WEBAPP_DATA_NAME"]
MARKER = NEW["NZCVM_WEBAPP_DATA_MARKER"]
SECOND_FILE = "models/ep2020.zarr/zarr.json"


def install(mantle: Mantle, *args: str) -> subprocess.CompletedProcess:
    return mantle.run(mantle.bundle / "install-public.sh", *args)


def check_previous_release_is_live(mantle: Mantle) -> None:
    assert mantle.unit.read_text() == PREVIOUS_UNIT
    assert mantle.state["loaded_unit"] == PREVIOUS_UNIT
    assert mantle.state["service"] == "active"
    containers = mantle.state["containers"]
    assert containers.keys() == mantle.live.keys()
    for name, container in containers.items():
        for key in ("image", "status", "label", "restart"):
            assert container[key] == mantle.live[name][key], name


def index_of(mantle: Mantle, *words: str) -> list[int]:
    """Where the calls that contain all these words come in the order of calls."""
    return [
        index
        for index, call in enumerate(mantle.calls)
        if call[0] != "sudo" and all(word in call for word in words)
    ]


def test_check_changes_nothing(mantle: Mantle):
    mantle.stage_bundle()
    before = mantle.snapshot()
    result = install(mantle, "--check")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "Every check passed. Nothing was changed."
    assert mantle.snapshot() == before
    assert mantle.calls_that_change_anything == []


def test_check_reports_a_model_being_generated(mantle: Mantle):
    mantle.stage_bundle()
    mantle.leave_unfinished_run()
    result = install(mantle, "--check")
    assert result.returncode == 0, result.stderr
    assert "A model is being generated" in result.stderr


def test_install_replaces_the_previous_release(mantle: Mantle):
    mantle.stage_bundle()
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    containers = mantle.state["containers"]
    for part, image in (("backend", BACKEND_ID), ("frontend", FRONTEND_ID)):
        new = containers[f"nzcvm_webapp_{part}"]
        assert (new["image"], new["status"]) == (image, "running")
        kept = f"nzcvm_webapp_{part}-pre-move"
        assert containers[kept] == mantle.live[kept]
    assert len(containers) == 4
    assert mantle.unit.read_text() == NEW_UNIT
    assert mantle.state["loaded_unit"] == NEW_UNIT
    assert mantle.state["service"] == "active"
    assert f"{mantle.release}/rollback-public.sh" in result.stdout.splitlines()[-1]


def test_trial_finishes_before_the_previous_release_stops(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    assert mantle.state["trials"] == 1
    trial_removed = max(index_of(mantle, "nzcvm_webapp_trial", "down"))
    assert trial_removed < min(index_of(mantle, "systemctl", "stop"))


def test_unit_that_was_disabled_by_hand_is_enabled_again(mantle: Mantle):
    """Otherwise the site would not come back after a reboot."""
    mantle.stage_bundle()
    mantle.update(enabled=False)
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    assert mantle.state["enabled"] is True


def test_images_are_loaded_from_the_bundle(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    (load,) = index_of(mantle, "image", "load")
    assert load < min(index_of(mantle, "nzcvm_webapp_trial", "up"))
    assert {BACKEND_ID, FRONTEND_ID} <= set(mantle.state["images"])
    assert (mantle.release / "images.tar.gz").exists(), "kept to load them again"


def test_images_that_are_there_are_not_loaded_again(mantle: Mantle):
    mantle.stage_bundle()
    mantle.update(images=[*mantle.state["images"], BACKEND_ID, FRONTEND_ID], free=0)
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    assert index_of(mantle, "image", "load") == []


def alter(name: str) -> Callable[[Mantle], None]:
    def change(mantle: Mantle) -> None:
        path = mantle.bundle / name
        path.write_bytes(path.read_bytes() + b"# changed\n")

    return change


def unlisted(mantle: Mantle) -> None:
    sums = mantle.bundle / "SHA256SUMS"
    kept = [line for line in sums.read_text().splitlines() if "images" not in line]
    sums.write_text("\n".join(kept) + "\n")


def data_missing(mantle: Mantle) -> None:
    (mantle.bundle / DATA / MARKER).unlink()


def data_extra(mantle: Mantle) -> None:
    (mantle.bundle / DATA / "extra.txt").write_text("?")


def data_folder_missing(mantle: Mantle) -> None:
    (mantle.bundle / DATA).rename(mantle.bundle / "elsewhere")


def installed_data_altered(mantle: Mantle) -> None:
    (mantle.data / MARKER).parent.mkdir(parents=True)
    (mantle.data / MARKER).write_text("{}\n")


def another_unit(mantle: Mantle) -> None:
    mantle.unit.write_text(PREVIOUS_UNIT.replace(PREVIOUS_ID, "20270101"))


def another_image(mantle: Mantle) -> None:
    containers = mantle.state["containers"]
    containers["nzcvm_webapp_backend"]["image"] = "sha256:" + "e" * 64
    mantle.update(containers=containers)


def unfinished_run(mantle: Mantle) -> None:
    mantle.leave_unfinished_run()


def unfinished_run_of_two_hours(mantle: Mantle) -> None:
    mantle.leave_unfinished_run(age_minutes=125)


def unfinished_run_in_scratch(mantle: Mantle) -> None:
    """As when the live release is this one's successor's previous release."""
    containers = mantle.state["containers"]
    containers["nzcvm_webapp_backend"]["scratch"] = str(mantle.scratch)
    mantle.update(containers=containers)
    mantle.leave_unfinished_run()


def state(**changes: object) -> Callable[[Mantle], None]:
    return lambda mantle: mantle.update(**changes)


def fault(name: str) -> Callable[[Mantle], None]:
    return state(faults=[name])


@pytest.mark.parametrize(
    "spoil, message",
    [
        pytest.param(alter("compose.yml"), "compose.yml", id="bundle_file_altered"),
        pytest.param(alter("images.tar.gz"), "images.tar.gz", id="images_altered"),
        pytest.param(unlisted, "images.tar.gz", id="bundle_file_not_listed"),
        pytest.param(data_missing, "dem.zarr", id="data_file_missing"),
        pytest.param(
            alter(f"{DATA}/{SECOND_FILE}"), "ep2020.zarr", id="data_file_altered"
        ),
        pytest.param(data_extra, "extra.txt", id="data_has_an_extra_file"),
        pytest.param(data_folder_missing, DATA, id="data_folder_missing"),
        pytest.param(
            installed_data_altered, "ep2020.zarr", id="installed_data_altered"
        ),
        pytest.param(state(mounted=False), "/mnt/new_data", id="drive_not_mounted"),
        pytest.param(state(host="quakecoregate"), "sudo on Mantle", id="another_host"),
        pytest.param(state(uid=1000), "sudo on Mantle", id="not_root"),
        pytest.param(another_unit, SERVICE, id="another_unit_installed"),
        pytest.param(another_image, PREVIOUS_ID, id="another_image_running"),
        pytest.param(
            state(service="activating"), PREVIOUS_ID, id="previous_not_running"
        ),
        pytest.param(state(free=2 * 1024**3), "3 GiB", id="system_disk_nearly_full"),
        pytest.param(
            fault("another_image_is_loaded"), BACKEND_ID, id="another_image_is_loaded"
        ),
        pytest.param(fault("copy_is_damaged"), "ep2020.zarr", id="copy_is_damaged"),
        pytest.param(fault("trial_unhealthy"), "trial", id="trial_unhealthy"),
        pytest.param(fault("wrong_engine"), "trial", id="trial_has_another_engine"),
        pytest.param(fault("wrong_data_tag"), "trial", id="trial_has_other_data"),
        pytest.param(unfinished_run, "A model is being generated", id="run"),
        pytest.param(
            unfinished_run_of_two_hours, "A model is being generated", id="long_run"
        ),
        pytest.param(
            unfinished_run_in_scratch, "A model is being generated", id="run_in_scratch"
        ),
        pytest.param(
            fault("model_started_during_trial"),
            "A model is being generated",
            id="run_started_during_trial",
        ),
        pytest.param(fault("exec_fails"), "Could not ask", id="cannot_ask_about_runs"),
    ],
)
def test_refusal_leaves_the_previous_release_running(
    mantle: Mantle, spoil: Callable[[Mantle], None], message: str
):
    mantle.stage_bundle()
    spoil(mantle)
    before = {k: mantle.state[k] for k in ("containers", "service", "loaded_unit")}
    unit = mantle.unit.read_text()
    result = install(mantle)
    assert result.returncode == 1
    assert message in result.stderr + result.stdout
    assert {key: mantle.state[key] for key in before} == before
    assert mantle.unit.read_text() == unit
    assert index_of(mantle, "systemctl", "stop") == []


@pytest.mark.parametrize("args", [["--check"], []])
def test_refuses_before_any_change_when_it_cannot_ask_about_runs(
    mantle: Mantle, args: list[str]
):
    mantle.stage_bundle()
    mantle.update(faults=["exec_fails"])
    result = install(mantle, *args)
    assert result.returncode == 1
    assert "Every check passed" not in result.stdout
    assert mantle.calls_that_change_anything == []


def test_nothing_is_installed_while_a_model_is_being_generated(mantle: Mantle):
    mantle.stage_bundle()
    mantle.leave_unfinished_run()
    assert install(mantle).returncode == 1
    assert mantle.calls_that_change_anything == []


def test_what_a_killed_run_left_behind_does_not_block_for_ever(mantle: Mantle):
    mantle.stage_bundle()
    mantle.leave_unfinished_run(age_minutes=140)
    result = install(mantle)
    assert result.returncode == 0, result.stderr


def test_copy_that_was_cut_short_is_replaced(mantle: Mantle):
    mantle.stage_bundle()
    partial = mantle.data.with_name(f".incoming-{DATA}")
    partial.mkdir(parents=True)
    (partial / "half.h5").write_text("velo")
    result = install(mantle)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (mantle.data / "half.h5").exists()


def test_refuses_when_the_new_service_is_installed_but_not_running(mantle: Mantle):
    mantle.switch_to_release()
    mantle.stage_bundle()
    mantle.update(service="activating")
    result = install(mantle)
    assert result.returncode == 1
    assert "rollback-public.sh" in result.stderr
    assert mantle.calls_that_change_anything == []


@pytest.mark.parametrize(
    "failure",
    [
        "service_stop_fails",
        "interrupted_during_stop",
        "unit_write_fails",
        "new_service_fails_to_start",
        "service_dies_after_start",
        "wrong_image_running",
        "port_does_not_answer",
        "sighup_during_start",
        "sigint_during_start",
    ],
)
def test_failed_switch_restores_the_previous_release(mantle: Mantle, failure: str):
    mantle.stage_bundle()
    mantle.update(faults=[failure])
    result = install(mantle)
    assert result.returncode != 0
    check_previous_release_is_live(mantle)
    assert "stand-in journal line" in result.stderr
    # The last line alone must tell the operator where things stand.
    last = result.stderr.splitlines()[-1]
    assert f"Release {PREVIOUS_ID} is back" in last


@pytest.mark.parametrize(
    "failure, reason",
    [
        ("service_dies_after_start", "nzcvm_webapp.service is not active"),
        ("wrong_image_running", "nzcvm_webapp_backend"),
        ("port_does_not_answer", "port 8888"),
    ],
)
def test_failed_last_check_is_named(mantle: Mantle, failure: str, reason: str):
    mantle.stage_bundle()
    mantle.update(faults=[failure])
    result = install(mantle)
    assert reason in result.stderr.split("The switch did not finish")[0]


def test_failed_return_is_the_last_thing_said(mantle: Mantle):
    mantle.stage_bundle()
    mantle.update(faults=["nothing_answers"])
    result = install(mantle)
    assert result.returncode != 0
    last = result.stderr.splitlines()[-1]
    assert "THE SITE IS DOWN" in last
    assert f"sudo bash {mantle.release}/rollback-public.sh" in last


@pytest.mark.parametrize("output", ["terminal", "pipe"])
def test_losing_the_output_restores_the_previous_release(mantle: Mantle, output: str):
    """Close it for real, as when an ssh session drops or ``| tee`` dies."""
    installer = mantle.stage_bundle()
    mantle.update(faults=["output_lost_during_start"])
    if output == "terminal":
        ours, theirs = pty.openpty()
        session = ["setsid", "--ctty"]
    else:
        ours, theirs = os.pipe()
        session = ["setsid"]
        # A pipe sends no signal by itself, so the switch must also fail.
        mantle.update(faults=["output_lost_during_start", "port_does_not_answer"])
    process = subprocess.Popen(
        [*session, "bash", str(installer)],
        env=mantle.env,
        cwd="/",
        stdin=theirs if output == "terminal" else subprocess.DEVNULL,
        stdout=theirs,
        stderr=theirs,
    )
    os.close(theirs)
    deadline = time.monotonic() + 30
    while not (mantle.fake / "starting").exists():
        assert time.monotonic() < deadline and process.poll() is None
        time.sleep(0.05)
    os.close(ours)
    assert process.wait(timeout=30) != 0
    mantle.check_no_violations()
    check_previous_release_is_live(mantle)


def test_install_can_be_repeated_after_a_failed_switch(mantle: Mantle):
    mantle.stage_bundle()
    mantle.update(faults=["new_service_fails_to_start"])
    assert install(mantle).returncode != 0
    mantle.update(faults=[])
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    assert mantle.unit.read_text() == NEW_UNIT


def test_release_can_be_installed_again_after_a_rollback(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    assert mantle.run(mantle.release / "rollback-public.sh").returncode == 0
    check_previous_release_is_live(mantle)
    # This time from the installed copy, where the files are already in place.
    result = mantle.run(mantle.release / "install-public.sh")
    assert result.returncode == 0, result.stderr
    assert mantle.unit.read_text() == NEW_UNIT


def test_second_install_reports_already_installed(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    before = mantle.snapshot()
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    assert f"{RELEASE_ID} is already installed" in result.stdout
    assert mantle.snapshot() == before


def test_installed_files_have_the_right_owners_and_modes(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    (chown,) = [call for call in mantle.calls if call[0] == "chown"]
    assert "-R" in chown and "root:root" in chown
    for call in mantle.calls:
        if call[0] == "install":
            owner = "nzcvm_webapp" if call[-1].endswith("/scratch") else "root"
            assert call[call.index("-o") + 1] == call[call.index("-g") + 1] == owner
    assert mantle.scratch.stat().st_mode & 0o777 == 0o700
    assert (mantle.data / SECOND_FILE).read_text() == "{}\n"
    for path in (*mantle.release.rglob("*"), mantle.data, *mantle.data.rglob("*")):
        mode = path.stat().st_mode & 0o777
        if path.is_dir() or path.suffix == ".sh":
            assert mode == 0o755, path
        else:
            assert mode == 0o644, path


@pytest.mark.parametrize("args", [["--update"], ["--check", "now"]])
def test_bad_usage_is_refused(mantle: Mantle, args: list[str]):
    mantle.stage_bundle()
    result = install(mantle, *args)
    assert result.returncode == 2
    assert "Usage" in result.stderr
    assert mantle.calls_that_change_anything == []


def test_previous_images_are_read_from_the_previous_release():
    """The stand-ins would hide it if both releases had the same images."""
    assert PREVIOUS["NZCVM_WEBAPP_BACKEND_IMAGE_ID"] != BACKEND_ID
    assert PREVIOUS["NZCVM_WEBAPP_FRONTEND_IMAGE_ID"] != FRONTEND_ID


def curl_calls(mantle: Mantle) -> list[str]:
    return [call[-1] for call in mantle.calls if call[0] == "curl"]


def test_last_check_asks_the_new_releases_address(mantle: Mantle):
    mantle.stage_bundle()
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    assert curl_calls(mantle) == [
        "http://127.0.0.1:18888/api/settings",
        "http://127.0.0.1:8888/api/settings",
    ]


def test_update_from_release_2_ends_with_the_way_back(mantle: Mantle):
    assert (PREVIOUS_ID, RELEASE_ID) == ("20261219", "20261220")
    mantle.stage_bundle()
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    last = result.stdout.splitlines()[-1]
    assert last.startswith("To return to release 20261219: sudo bash ")
    assert last.endswith("/releases/20261220/rollback-public.sh")


def test_failed_switch_returns_to_release_2_and_checks_its_address(mantle: Mantle):
    mantle.stage_bundle()
    mantle.update(faults=["port_does_not_answer"])
    result = install(mantle)
    assert result.returncode != 0
    check_previous_release_is_live(mantle)
    # The new site was asked in its way, and then release 2's in its own.
    assert curl_calls(mantle)[-2:] == [
        "http://127.0.0.1:8888/api/settings",
        "http://127.0.0.1:8888/model-versions/list",
    ]
