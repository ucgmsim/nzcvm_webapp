"""Install the release over the old deployment, and fail in every way we can."""

import os
import pty
import subprocess
import time
from collections.abc import Callable

import pytest
from conftest import (
    BACKEND_ID,
    FRONTEND_ID,
    NEW_UNIT,
    OLD_BACKEND,
    OLD_FRONTEND,
    OLD_UNIT,
    SERVICE,
    Mantle,
)

OLD_CONTAINERS = {
    "nzcvm_webapp_backend": OLD_BACKEND,
    "nzcvm_webapp_frontend": OLD_FRONTEND,
}


def install(mantle: Mantle, *args: str) -> subprocess.CompletedProcess:
    return mantle.run(mantle.bundle / "install-public.sh", *args)


def check_old_site_is_untouched(mantle: Mantle) -> None:
    assert mantle.state["containers"] == OLD_CONTAINERS
    assert mantle.unit.read_text() == OLD_UNIT
    assert mantle.state["loaded_unit"] == OLD_UNIT


def index_of(mantle: Mantle, *words: str) -> list[int]:
    """Where the calls that contain all these words come in the order of calls."""
    return [
        index
        for index, call in enumerate(mantle.calls)
        if all(word in call for word in words)
    ]


def test_check_changes_nothing(mantle: Mantle):
    mantle.stage_bundle()
    before = mantle.snapshot()
    result = install(mantle, "--check")
    assert result.returncode == 0, result.stderr
    assert "Nothing was changed" in result.stdout
    assert BACKEND_ID in result.stdout and FRONTEND_ID in result.stdout
    assert mantle.snapshot() == before
    assert mantle.calls_that_change_anything == []


def test_check_reports_a_model_being_generated(mantle: Mantle):
    mantle.stage_bundle()
    mantle.update(faults=["model_being_generated"])
    result = install(mantle, "--check")
    assert result.returncode == 0, result.stderr
    assert "A model is being generated" in result.stdout + result.stderr


def test_install_switches_to_the_new_release(mantle: Mantle):
    mantle.stage_bundle()
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    containers = mantle.state["containers"]
    kept = {"status": "exited", "restart": "no"}
    assert containers["nzcvm_webapp_backend-pre-move"] == {**OLD_BACKEND, **kept}
    assert containers["nzcvm_webapp_frontend-pre-move"] == {**OLD_FRONTEND, **kept}
    for part, image in (("backend", BACKEND_ID), ("frontend", FRONTEND_ID)):
        new = containers[f"nzcvm_webapp_{part}"]
        assert (new["image"], new["status"], new["label"]) == (
            image,
            "running",
            SERVICE,
        )
    assert len(containers) == 4
    assert mantle.unit.read_text() == NEW_UNIT
    assert mantle.state["loaded_unit"] == NEW_UNIT
    assert mantle.state["service"] == "active"
    assert (mantle.release / f"previous-{SERVICE}").read_text() == OLD_UNIT
    assert f"{mantle.release}/rollback-public.sh" in result.stdout


def test_trial_finishes_before_the_old_containers_stop(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    trial_removed = max(index_of(mantle, "nzcvm_webapp_trial", "down"))
    old_stopped = [
        index
        for index, call in enumerate(mantle.calls)
        if call[0] == "docker" and call[3] in {"stop", "update", "rename"}
    ]
    assert mantle.state["trials"] == 1
    assert trial_removed < min(old_stopped)


def test_old_unit_is_never_started_or_stopped(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    verbs = []
    for record in mantle.records:
        if record.argv[0] == "systemctl" and record.argv[1] in {
            "start",
            "stop",
            "restart",
            "enable",
            "disable",
        }:
            verbs.append(record.argv[1])
            assert record.unit_text == NEW_UNIT
            assert record.loaded_unit == NEW_UNIT
    assert verbs == ["enable", "start"]


def another_image(mantle: Mantle) -> None:
    other = {**OLD_BACKEND, "image": "sha256:" + "e" * 64}
    mantle.update(containers={**OLD_CONTAINERS, "nzcvm_webapp_backend": other})


def alter(name: str) -> Callable[[Mantle], None]:
    def change(mantle: Mantle) -> None:
        path = mantle.bundle / name
        path.write_text(path.read_text() + "# changed\n")

    return change


def unlisted(mantle: Mantle) -> None:
    sums = mantle.bundle / "SHA256SUMS"
    kept = [line for line in sums.read_text().splitlines() if "rollback" not in line]
    sums.write_text("\n".join(kept) + "\n")


def data_missing(mantle: Mantle) -> None:
    (mantle.bundle / "nzcvm_data-f8fc1c9/nzcvm_registry.yaml").unlink()


def data_extra(mantle: Mantle) -> None:
    (mantle.bundle / "nzcvm_data-f8fc1c9/extra.txt").write_text("?")


def data_folder_missing(mantle: Mantle) -> None:
    (mantle.bundle / "nzcvm_data-f8fc1c9").rename(mantle.bundle / "elsewhere")


def installed_data_altered(mantle: Mantle) -> None:
    mantle.data.mkdir(parents=True)
    (mantle.data / "nzcvm_registry.yaml").write_text("tomography: []\n")


def state(**changes: object) -> Callable[[Mantle], None]:
    return lambda mantle: mantle.update(**changes)


def fault(name: str) -> Callable[[Mantle], None]:
    return state(faults=[name])


def another_previous_unit(mantle: Mantle) -> None:
    mantle.release.mkdir(parents=True)
    (mantle.release / f"previous-{SERVICE}").write_text("[Service]\nExecStart=x\n")


@pytest.mark.parametrize(
    "spoil, message",
    [
        pytest.param(another_image, "cut the bundle again", id="another_image"),
        pytest.param(alter("compose.yml"), "compose.yml", id="bundle_file_altered"),
        pytest.param(unlisted, "rollback-public.sh", id="bundle_file_not_listed"),
        pytest.param(data_missing, "nzcvm_registry.yaml", id="data_file_missing"),
        pytest.param(
            alter("nzcvm_data-f8fc1c9/tomography/ep2020.h5"),
            "ep2020.h5",
            id="data_file_altered",
        ),
        pytest.param(data_extra, "extra.txt", id="data_has_an_extra_file"),
        pytest.param(
            data_folder_missing, "nzcvm_data-f8fc1c9", id="data_folder_missing"
        ),
        pytest.param(installed_data_altered, "ep2020.h5", id="installed_data_altered"),
        pytest.param(state(mounted=False), "/mnt/new_data", id="drive_not_mounted"),
        pytest.param(state(service="active"), SERVICE, id="old_service_active"),
        pytest.param(state(host="quakecoregate"), "sudo on Mantle", id="another_host"),
        pytest.param(state(uid=1000), "sudo on Mantle", id="not_root"),
        pytest.param(fault("copy_is_damaged"), "ep2020.h5", id="copy_is_damaged"),
        pytest.param(fault("trial_unhealthy"), "trial", id="trial_unhealthy"),
        pytest.param(
            fault("model_being_generated"),
            "A model is being generated",
            id="model_being_generated",
        ),
        pytest.param(
            fault("model_started_during_trial"),
            "A model is being generated",
            id="model_started_during_trial",
        ),
        pytest.param(
            another_previous_unit, f"previous-{SERVICE}", id="another_previous_unit"
        ),
    ],
)
def test_refusal_leaves_the_old_site_running(
    mantle: Mantle, spoil: Callable[[Mantle], None], message: str
):
    mantle.stage_bundle()
    spoil(mantle)
    containers = mantle.state["containers"]
    result = install(mantle)
    assert result.returncode == 1
    assert message in result.stderr + result.stdout
    assert mantle.state["containers"] == containers
    assert mantle.unit.read_text() == OLD_UNIT
    assert index_of(mantle, "systemctl", "start") == []


@pytest.mark.parametrize("args", [["--check"], []])
def test_refuses_when_it_cannot_ask_about_running_models(
    mantle: Mantle, args: list[str]
):
    mantle.stage_bundle()
    mantle.update(faults=["exec_fails", "model_being_generated"])
    result = install(mantle, *args)
    assert result.returncode == 1
    assert "Could not ask" in result.stderr
    assert "Every check passed" not in result.stdout
    assert mantle.calls_that_change_anything == []


def test_nothing_is_installed_while_a_model_is_being_generated(mantle: Mantle):
    mantle.stage_bundle()
    mantle.update(faults=["model_being_generated"])
    assert install(mantle).returncode == 1
    assert mantle.calls_that_change_anything == []


def test_copy_that_was_cut_short_is_replaced(mantle: Mantle):
    mantle.stage_bundle()
    partial = mantle.data.with_name(f".incoming-{mantle.data.name}")
    partial.mkdir(parents=True)
    (partial / "half.h5").write_text("velo")
    result = install(mantle)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (mantle.data / "half.h5").exists()


def test_refuses_when_the_old_containers_are_not_running(mantle: Mantle):
    """As after an attempt that was killed with no chance to roll back."""
    mantle.stage_bundle()
    mantle.update(
        containers={
            f"{name}-pre-move": {**container, "status": "exited"}
            for name, container in OLD_CONTAINERS.items()
        }
    )
    result = install(mantle)
    assert result.returncode == 1
    assert "rollback-public.sh" in result.stderr
    assert mantle.calls_that_change_anything == []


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
        "docker_stop_fails",
        "interrupted_during_stop",
        "second_rename_fails",
        "unit_write_fails",
        "new_service_fails_to_start",
        "service_dies_after_start",
        "wrong_image_running",
        "port_does_not_answer",
        "sighup_during_start",
        "sigint_during_start",
    ],
)
def test_failed_switch_restores_the_old_site(mantle: Mantle, failure: str):
    mantle.stage_bundle()
    mantle.update(faults=[failure])
    result = install(mantle)
    assert result.returncode != 0
    check_old_site_is_untouched(mantle)
    assert mantle.state["service"] in {"failed", "inactive"}
    assert "stand-in journal line" in result.stderr
    # The last line alone must tell the operator where things stand.
    assert "The old site is back" in result.stderr.splitlines()[-1]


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
    before_return = result.stderr.split("bringing the old site back")[0]
    assert reason in before_return


def test_failed_return_is_the_last_thing_said(mantle: Mantle):
    mantle.stage_bundle()
    mantle.update(faults=["nothing_answers"])
    result = install(mantle)
    assert result.returncode != 0
    last = result.stderr.splitlines()[-1]
    assert "THE SITE IS DOWN" in last
    assert f"sudo bash {mantle.release}/rollback-public.sh" in last


@pytest.mark.parametrize("output", ["terminal", "pipe"])
def test_losing_the_output_restores_the_old_site(mantle: Mantle, output: str):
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
    check_old_site_is_untouched(mantle)
    assert mantle.state["service"] == "inactive"


def test_install_can_be_repeated_after_a_failed_switch(mantle: Mantle):
    mantle.stage_bundle()
    mantle.update(faults=["new_service_fails_to_start"])
    assert install(mantle).returncode != 0
    mantle.update(faults=[])
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    assert mantle.state["service"] == "active"
    assert (mantle.release / f"previous-{SERVICE}").read_text() == OLD_UNIT


def test_release_can_be_installed_again_after_a_rollback(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    assert mantle.run(mantle.release / "rollback-public.sh").returncode == 0
    check_old_site_is_untouched(mantle)
    # This time from the installed copy, where the files are already in place.
    result = mantle.run(mantle.release / "install-public.sh")
    assert result.returncode == 0, result.stderr
    assert mantle.state["service"] == "active"


def test_second_install_reports_already_installed(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    before = mantle.snapshot()
    result = install(mantle)
    assert result.returncode == 0, result.stderr
    assert "already installed" in result.stdout
    assert mantle.snapshot() == before


def test_installed_files_are_root_owned_and_world_readable(mantle: Mantle):
    mantle.stage_bundle()
    assert install(mantle).returncode == 0
    (chown,) = [call for call in mantle.calls if call[0] == "chown"]
    assert "-R" in chown and "root:root" in chown
    for call in mantle.calls:
        if call[0] == "install":
            assert call[call.index("-o") + 1] == call[call.index("-g") + 1] == "root"
    assert (mantle.data / "tomography/ep2020.h5").read_text() == "velocities\n"
    assert [path.name for path in mantle.data.parent.iterdir()] == [mantle.data.name]
    for path in (mantle.app, *mantle.app.rglob("*")):
        if path.is_relative_to(mantle.bundle.parent):
            continue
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
