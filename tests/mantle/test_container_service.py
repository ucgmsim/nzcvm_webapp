"""Run the whole service script against stand-in commands."""

import os
import subprocess

import pytest
from conftest import BACKEND_ID, FRONTEND_ID, NEW, Mantle


def service(mantle: Mantle, action: str):
    return mantle.run(mantle.release / "container-service.sh", action)


def compose_calls(mantle: Mantle, verb: str) -> list:
    return [r for r in mantle.records if "compose" in r.argv and verb in r.argv]


def test_prepare_waits_for_docker(mantle: Mantle):
    mantle.install_release()
    mantle.update(docker_delays=2)
    result = service(mantle, "prepare")
    assert result.returncode == 0, result.stderr
    assert len([c for c in mantle.calls if c[0] == "docker" and "info" in c]) == 3


def test_prepare_fails_before_docker_when_drive_is_not_mounted(mantle: Mantle):
    mantle.install_release()
    mantle.update(mounted=False)
    before = mantle.snapshot()
    result = service(mantle, "prepare")
    assert result.returncode == 1
    assert "/mnt/new_data is not mounted" in result.stderr
    assert not any(c[0] == "docker" for c in mantle.calls)
    assert mantle.snapshot() == before


@pytest.mark.parametrize("missing", [BACKEND_ID, FRONTEND_ID])
def test_prepare_fails_when_an_image_is_missing(mantle: Mantle, missing: str):
    mantle.install_release()
    mantle.update(images=[i for i in (BACKEND_ID, FRONTEND_ID) if i != missing])
    result = service(mantle, "prepare")
    assert result.returncode == 1
    assert missing in result.stderr


def test_prepare_needs_the_releases_marker_file(mantle: Mantle):
    mantle.install_release()
    (mantle.data / "resources/dem.zarr/zarr.json").unlink()
    result = service(mantle, "prepare")
    assert result.returncode == 1
    assert "resources/dem.zarr/zarr.json" in result.stderr
    assert compose_calls(mantle, "down") == []


def test_prepare_removes_what_this_service_left_behind(mantle: Mantle):
    mantle.install_release()
    left = mantle.containers(NEW)["nzcvm_webapp_backend"]
    mantle.update(containers={"nzcvm_webapp_backend": {**left, "status": "exited"}})
    assert service(mantle, "prepare").returncode == 0
    assert mantle.state["containers"] == {}


def test_prepare_empties_scratch(mantle: Mantle):
    """No run outlives the service, so whatever is there is left over."""
    mantle.install_release()
    (mantle.scratch / "a-run/nzcvm_output").mkdir(parents=True)
    (mantle.scratch / "place-0").touch()
    result = service(mantle, "prepare")
    assert result.returncode == 0, result.stderr
    assert mantle.scratch.is_dir() and list(mantle.scratch.iterdir()) == []


@pytest.mark.parametrize("mode", [None, 0o500], ids=["missing", "read_only"])
def test_prepare_fails_when_models_could_not_be_written(
    mantle: Mantle, mode: int | None
):
    mantle.install_release()
    if mode is None:
        mantle.scratch.rmdir()
    else:
        mantle.scratch.chmod(mode)
    result = service(mantle, "prepare")
    assert result.returncode == 1
    assert "scratch" in result.stderr


def test_trial_leaves_the_live_runs_alone(mantle: Mantle):
    mantle.install_release()
    mantle.update(containers=mantle.live)
    (mantle.scratch / "a-run/nzcvm_output").mkdir(parents=True)
    assert service(mantle, "trial").returncode == 0
    assert (mantle.scratch / "a-run/nzcvm_output").exists()


@pytest.mark.parametrize("action", ["prepare", "stop", "cleanup"])
def test_container_without_our_label_is_left_alone(mantle: Mantle, action: str):
    mantle.install_release()
    foreign = {**mantle.containers(NEW)["nzcvm_webapp_backend"], "label": ""}
    mantle.update(containers={"nzcvm_webapp_backend": foreign})
    before = mantle.state["containers"]
    result = service(mantle, action)
    assert result.returncode == 1
    assert "nzcvm_webapp_backend" in result.stderr
    assert mantle.state["containers"] == before


@pytest.mark.parametrize("action", ["stop", "cleanup"])
def test_nothing_to_stop_is_not_an_error(mantle: Mantle, action: str):
    mantle.install_release()
    assert service(mantle, action).returncode == 0


def test_run_is_foreground_and_stops_when_either_container_exits(mantle: Mantle):
    mantle.install_release()
    assert service(mantle, "run").returncode == 0
    (up,) = compose_calls(mantle, "up")
    at = up.argv.index("compose")
    assert up.argv[at + 1 : at + 3] == ["-p", "nzcvm_webapp_release"]
    assert "--abort-on-container-exit" in up.argv and "-d" not in up.argv
    assert up.env["NZCVM_WEBAPP_DATA_DIR"] == str(mantle.data)
    assert up.env["NZCVM_WEBAPP_SCRATCH_DIR"] == str(mantle.scratch)
    containers = mantle.state["containers"]
    assert containers["nzcvm_webapp_backend"]["image"] == BACKEND_ID
    assert containers["nzcvm_webapp_frontend"]["image"] == FRONTEND_ID
    assert containers["nzcvm_webapp_frontend"]["port"] == "8888"


@pytest.mark.parametrize(
    "status, health, expected",
    [
        ("running", "healthy", 0),
        ("running", "unhealthy", 1),
        ("exited", "unhealthy", 1),
    ],
)
def test_healthy_reports_the_frontend(
    mantle: Mantle, status: str, health: str, expected: int
):
    mantle.install_release()
    service(mantle, "run")
    containers = mantle.state["containers"]
    containers["nzcvm_webapp_frontend"].update(status=status, health=health)
    mantle.update(containers=containers)
    assert service(mantle, "healthy").returncode == expected


@pytest.mark.parametrize("action", ["cleanup", "trial"])
def test_service_does_not_depend_on_the_callers_folder(mantle: Mantle, action: str):
    release = mantle.install_release()
    script = release / "container-service.sh"
    result = mantle.run_from_closed_folder(script, action)
    assert result.returncode == 0, result.stderr


def test_healthy_stops_waiting_when_the_service_has_ended(mantle: Mantle):
    mantle.install_release()
    ended = subprocess.Popen(["true"])
    ended.wait()
    mantle.extra_env = {"MAINPID": str(ended.pid)}  # as systemd gives it
    result = service(mantle, "healthy")
    assert result.returncode == 1
    assert "ended" in result.stderr


def test_healthy_waits_while_the_service_runs(mantle: Mantle):
    mantle.install_release()
    service(mantle, "run")
    mantle.extra_env = {"MAINPID": str(os.getpid())}
    assert service(mantle, "healthy").returncode == 0


def test_trial_uses_its_own_names_project_and_port(mantle: Mantle):
    mantle.install_release()
    mantle.update(containers=mantle.live)
    before = mantle.state["containers"]
    result = service(mantle, "trial")
    assert result.returncode == 0, result.stderr
    (up,) = compose_calls(mantle, "up")
    assert up.env["NZCVM_WEBAPP_NAME_PREFIX"] == "trial-"
    assert up.env["NZCVM_WEBAPP_PUBLISH"] == "127.0.0.1:18888"
    assert "nzcvm_webapp_trial" in up.argv
    assert mantle.state["containers"] == before


def curl_calls(mantle: Mantle) -> list[str]:
    return [call[-1] for call in mantle.calls if call[0] == "curl"]


def test_trial_asks_the_releases_check_address(mantle: Mantle):
    mantle.install_release()
    mantle.update(containers=mantle.live)
    result = service(mantle, "trial")
    assert result.returncode == 0, result.stderr
    assert curl_calls(mantle) == ["http://127.0.0.1:18888/api/settings"]
    assert "2026.12.6" in result.stdout and "v2026.12.6" in result.stdout


def test_trial_refuses_another_engine_version(mantle: Mantle):
    mantle.install_release()
    mantle.update(faults=["wrong_engine"], containers=mantle.live)
    result = service(mantle, "trial")
    assert result.returncode == 1
    assert (
        "2026.1.1" in result.stderr
        and NEW["NZCVM_WEBAPP_ENGINE_VERSION"] in result.stderr
    )


def test_trial_refuses_another_data_tag(mantle: Mantle):
    mantle.install_release()
    mantle.update(faults=["wrong_data_tag"], containers=mantle.live)
    result = service(mantle, "trial")
    assert result.returncode == 1
    assert (
        "v2026.1.1" in result.stderr and NEW["NZCVM_WEBAPP_DATA_TAG"] in result.stderr
    )


def test_backend_gets_the_data_tag_and_the_data_folder(mantle: Mantle):
    mantle.install_release()
    assert service(mantle, "run").returncode == 0
    (up,) = compose_calls(mantle, "up")
    assert up.env["NZCVM_WEBAPP_DATA_TAG"] == "v2026.12.6"
    assert up.env["NZCVM_WEBAPP_DATA_DIR"] == str(mantle.data)
    compose = (mantle.release / "compose.yml").read_text()
    assert "target: /nzcvm\n" in compose
    assert "NZCVM_DATA_TAG: ${NZCVM_WEBAPP_DATA_TAG:?}" in compose
    assert "http://127.0.0.1/api/settings" in compose
    assert "model-versions" not in compose and "nzcvm_data" not in compose


@pytest.mark.parametrize("fault", ["trial_unhealthy", "wrong_engine", "wrong_data_tag"])
def test_failed_trial_removes_its_containers(mantle: Mantle, fault: str):
    mantle.install_release()
    mantle.update(faults=[fault], containers=mantle.live)
    before = mantle.state["containers"]
    result = service(mantle, "trial")
    assert result.returncode == 1
    assert mantle.state["trials"] == 1
    assert mantle.state["containers"] == before


def test_trial_replaces_one_that_was_cut_short(mantle: Mantle):
    mantle.install_release()
    live = mantle.containers(NEW)["nzcvm_webapp_backend"]
    left = {**live, "project": "nzcvm_webapp_trial"}
    mantle.update(containers=mantle.live)
    before = mantle.state["containers"]
    mantle.update(containers={**before, "trial-nzcvm_webapp_backend": left})
    assert service(mantle, "trial").returncode == 0
    assert mantle.state["containers"] == before


@pytest.mark.parametrize("args", [[], ["restart"], ["stop", "now"]])
def test_bad_usage_is_refused(mantle: Mantle, args: list[str]):
    mantle.install_release()
    result = mantle.run(mantle.release / "container-service.sh", *args)
    assert result.returncode == 2
    assert "Usage" in result.stderr
    assert mantle.calls == []
