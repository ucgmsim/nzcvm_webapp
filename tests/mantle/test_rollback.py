"""Return to the previous release."""

from collections.abc import Callable

import pytest
from conftest import (
    MARKER,
    NEW_UNIT,
    PREVIOUS,
    PREVIOUS_ID,
    PREVIOUS_UNIT,
    SERVICE,
    Mantle,
)


def rollback(mantle: Mantle):
    return mantle.run(mantle.release / "rollback-public.sh")


def check_previous_release_is_live(mantle: Mantle) -> None:
    live = mantle.state["containers"]
    for part in ("backend", "frontend"):
        container = live[f"nzcvm_webapp_{part}"]
        assert container["image"] == PREVIOUS[f"NZCVM_WEBAPP_{part.upper()}_IMAGE_ID"]
        assert container["status"] == "running"
    assert len(live) == 4, "the containers from before the move are still there"
    assert mantle.unit.read_text() == PREVIOUS_UNIT
    assert mantle.state["loaded_unit"] == PREVIOUS_UNIT
    assert mantle.state["service"] == "active"


def test_rollback_returns_to_the_previous_release(mantle: Mantle):
    mantle.switch_to_release()
    result = rollback(mantle)
    assert result.returncode == 0, result.stderr
    check_previous_release_is_live(mantle)
    assert PREVIOUS_ID in result.stdout


def test_rollback_does_not_depend_on_the_callers_folder(mantle: Mantle):
    """As when run from a home or staging folder that only arr65 can enter."""
    release = mantle.switch_to_release()
    result = mantle.run_from_closed_folder(release / "rollback-public.sh")
    assert result.returncode == 0, result.stderr
    check_previous_release_is_live(mantle)


@pytest.mark.parametrize(
    "partial",
    [
        "service_stopped",
        "service_stopping",
        "unit_not_loaded",
        "unit_not_started",
        "new_service_retrying",
        "rollback_cut_short",
    ],
)
def test_rollback_completes_from_any_partial_switch(mantle: Mantle, partial: str):
    mantle.switch_to_release()
    gone = {k: v for k, v in mantle.live.items() if k.endswith("-pre-move")}
    if partial == "service_stopping":
        mantle.update(service="deactivating", containers=mantle.live)
    else:
        mantle.update(service="inactive", containers=gone)
    if partial in {"service_stopped", "service_stopping"}:
        mantle.unit.write_text(PREVIOUS_UNIT)
    if partial in {"service_stopped", "service_stopping", "unit_not_loaded"}:
        mantle.update(loaded_unit=PREVIOUS_UNIT)
    if partial == "new_service_retrying":
        mantle.update(service="activating")
    if partial == "rollback_cut_short":
        mantle.unit.write_text(PREVIOUS_UNIT)
        assert mantle.state["loaded_unit"] == NEW_UNIT
    result = rollback(mantle)
    assert result.returncode == 0, result.stderr
    check_previous_release_is_live(mantle)


def test_rollback_works_with_a_unit_that_was_disabled(mantle: Mantle):
    mantle.switch_to_release()
    mantle.update(enabled=False)
    result = rollback(mantle)
    assert result.returncode == 0, result.stderr
    check_previous_release_is_live(mantle)


def test_rollback_run_twice_is_harmless(mantle: Mantle):
    mantle.switch_to_release()
    assert rollback(mantle).returncode == 0
    before = mantle.snapshot()
    earlier = len(mantle.calls)
    result = rollback(mantle)
    assert result.returncode == 0, result.stderr
    assert mantle.snapshot() == before
    # The site is serving by now, and must not be interrupted again.
    assert not any("stop" in c or "start" in c for c in mantle.calls[earlier:])


def lose_images(mantle: Mantle) -> None:
    images = mantle.state["images"]
    mantle.update(
        images=[i for i in images if i != PREVIOUS["NZCVM_WEBAPP_BACKEND_IMAGE_ID"]]
    )


def lose_data(mantle: Mantle) -> None:
    name = PREVIOUS["NZCVM_WEBAPP_DATA_NAME"]
    (mantle.app / "data" / name / MARKER).unlink()


def lose_release(mantle: Mantle) -> None:
    mantle.previous.rename(mantle.previous.with_name("elsewhere"))


def install_later_release(mantle: Mantle) -> None:
    later = NEW_UNIT.replace("/releases/20261220/", "/releases/20270101/")
    mantle.unit.write_text(later)


@pytest.mark.parametrize(
    "spoil, message",
    [
        (lose_images, PREVIOUS["NZCVM_WEBAPP_BACKEND_IMAGE_ID"]),
        (lose_data, PREVIOUS["NZCVM_WEBAPP_DATA_NAME"]),
        (lose_release, PREVIOUS_ID),
        (install_later_release, SERVICE),
        (lambda mantle: mantle.update(host="quakecoregate"), "sudo on Mantle"),
        (lambda mantle: mantle.update(uid=1000), "sudo on Mantle"),
    ],
    ids=["images", "data", "release", "later_release", "host", "user"],
)
def test_rollback_that_cannot_work_leaves_the_new_release_running(
    mantle: Mantle, spoil: Callable[[Mantle], None], message: str
):
    mantle.switch_to_release()
    spoil(mantle)
    result = rollback(mantle)
    assert result.returncode == 1
    assert message in result.stderr
    assert mantle.calls_that_change_anything == []


def test_rollback_reports_a_site_that_does_not_answer(mantle: Mantle):
    mantle.switch_to_release()
    mantle.update(faults=["nothing_answers"])
    result = rollback(mantle)
    assert result.returncode == 1
    assert "does not answer" in result.stderr


def curl_calls(mantle: Mantle) -> list[str]:
    return [call[-1] for call in mantle.calls if call[0] == "curl"]


def test_rollback_to_release_2_looks_for_its_marker_and_address(mantle: Mantle):
    """Release 2's folder does not say what its marker file and address are."""
    assert "NZCVM_WEBAPP_DATA_MARKER" not in PREVIOUS
    assert "NZCVM_WEBAPP_CHECK_PATH" not in PREVIOUS
    mantle.switch_to_release()
    result = rollback(mantle)
    assert result.returncode == 0, result.stderr
    assert curl_calls(mantle) == ["http://127.0.0.1:8888/model-versions/list"]


def test_rollback_to_a_release_with_its_own_settings_uses_them(mantle: Mantle):
    """As a later release will return to this one."""
    mantle.switch_to_release()
    env = mantle.previous / "deployment.env"
    env.write_text(
        env.read_text()
        + "NZCVM_WEBAPP_DATA_MARKER=resources/dem.zarr/zarr.json\n"
        + "NZCVM_WEBAPP_CHECK_PATH=api/settings\n"
        + "NZCVM_WEBAPP_ENGINE_VERSION=2026.12.6\nNZCVM_WEBAPP_DATA_TAG=v2026.12.6\n"
    )
    data = mantle.app / "data" / PREVIOUS["NZCVM_WEBAPP_DATA_NAME"]
    # Its old marker file alone is not enough any more.
    result = rollback(mantle)
    assert result.returncode == 1
    assert "resources/dem.zarr/zarr.json" in result.stderr or str(data) in result.stderr
    assert mantle.calls_that_change_anything == []
    (data / "resources/dem.zarr").mkdir(parents=True)
    (data / "resources/dem.zarr/zarr.json").write_text("{}\n")
    containers = mantle.state["containers"]
    result = rollback(mantle)
    # The previous release's containers answer api/settings only if they have an
    # engine, which the stand-in takes from the environment of their start.
    assert "api/settings" in " ".join(curl_calls(mantle))
    assert "model-versions/list" not in " ".join(curl_calls(mantle))
    assert containers.keys() == mantle.state["containers"].keys()
