"""Return to the containers that ran before the move."""

import pytest
from conftest import (
    NEW_UNIT,
    OLD_BACKEND,
    OLD_FRONTEND,
    OLD_UNIT,
    Mantle,
)

OLD_CONTAINERS = {
    "nzcvm_webapp_backend": OLD_BACKEND,
    "nzcvm_webapp_frontend": OLD_FRONTEND,
}


def rollback(mantle: Mantle):
    return mantle.run(mantle.release / "rollback-public.sh")


def test_rollback_restores_old_containers_and_unit(mantle: Mantle):
    mantle.switch_to_release()
    result = rollback(mantle)
    assert result.returncode == 0, result.stderr
    # The same containers, running, with their restart policy back to "always".
    assert mantle.state["containers"] == OLD_CONTAINERS
    assert mantle.unit.read_text() == OLD_UNIT
    assert mantle.state["loaded_unit"] == OLD_UNIT
    assert mantle.state["service"] == "inactive"


def test_rollback_does_not_depend_on_the_callers_folder(mantle: Mantle):
    """As when run from a home or staging folder that only arr65 can enter."""
    release = mantle.switch_to_release()
    result = mantle.run_from_closed_folder(release / "rollback-public.sh")
    assert result.returncode == 0, result.stderr
    assert mantle.state["containers"] == OLD_CONTAINERS


def test_old_unit_is_never_started_or_stopped(mantle: Mantle):
    mantle.switch_to_release()
    assert rollback(mantle).returncode == 0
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
    assert verbs == ["stop"]


@pytest.mark.parametrize("missing", ["backend", "frontend"])
def test_rollback_refuses_when_an_old_container_is_gone(mantle: Mantle, missing: str):
    mantle.switch_to_release()
    containers = mantle.state["containers"]
    del containers[f"nzcvm_webapp_{missing}-pre-move"]
    mantle.update(containers=containers)
    before = mantle.snapshot()
    result = rollback(mantle)
    assert result.returncode == 1
    assert f"nzcvm_webapp_{missing}" in result.stderr
    assert mantle.calls_that_change_anything == []
    assert mantle.snapshot() == before


@pytest.mark.parametrize(
    "partial",
    [
        "neither_renamed",
        "only_frontend_renamed",
        "both_renamed",
        "unit_not_loaded",
        "new_service_retrying",
    ],
)
def test_rollback_completes_from_any_partial_switch(mantle: Mantle, partial: str):
    mantle.switch_to_release()
    live = mantle.state["containers"]
    backend = live["nzcvm_webapp_backend-pre-move"]
    frontend = live["nzcvm_webapp_frontend-pre-move"]
    renamed = {"neither_renamed": 0, "only_frontend_renamed": 1}.get(partial, 2)
    mantle.update(
        containers={
            f"nzcvm_webapp_frontend{'-pre-move' if renamed >= 1 else ''}": frontend,
            f"nzcvm_webapp_backend{'-pre-move' if renamed >= 2 else ''}": backend,
        },
        service="failed",
        loaded_unit=OLD_UNIT,
    )
    if partial == "new_service_retrying":
        mantle.update(service="activating", loaded_unit=NEW_UNIT)
    elif partial != "unit_not_loaded":
        mantle.unit.write_text(OLD_UNIT)
    result = rollback(mantle)
    assert result.returncode == 0, result.stderr
    assert mantle.state["containers"] == OLD_CONTAINERS
    assert mantle.unit.read_text() == OLD_UNIT
    assert mantle.state["service"] != "activating"


def test_rollback_run_twice_is_harmless(mantle: Mantle):
    mantle.switch_to_release()
    assert rollback(mantle).returncode == 0
    before = mantle.snapshot()
    earlier = len(mantle.calls)
    result = rollback(mantle)
    assert result.returncode == 0, result.stderr
    assert mantle.snapshot() == before
    # The old site is serving by now, and must not be interrupted again.
    assert not any("stop" in call for call in mantle.calls[earlier:])


def test_rollback_finishes_one_that_was_cut_short(mantle: Mantle):
    mantle.switch_to_release()
    mantle.unit.write_text(OLD_UNIT)
    containers = mantle.state["containers"]
    for name in OLD_CONTAINERS:
        del containers[name]
    mantle.update(containers=containers, service="inactive")
    assert mantle.state["loaded_unit"] == NEW_UNIT
    assert rollback(mantle).returncode == 0
    assert mantle.state["loaded_unit"] == OLD_UNIT
    assert mantle.state["containers"] == OLD_CONTAINERS


def test_rollback_refuses_after_a_later_release(mantle: Mantle):
    mantle.switch_to_release()
    later = NEW_UNIT.replace("/releases/20261218/", "/releases/20270101/")
    mantle.unit.write_text(later)
    result = rollback(mantle)
    assert result.returncode == 1
    assert "nzcvm_webapp.service" in result.stderr
    assert mantle.calls_that_change_anything == []


def test_rollback_reports_a_site_that_does_not_answer(mantle: Mantle):
    mantle.switch_to_release()
    containers = mantle.state["containers"]
    containers["nzcvm_webapp_frontend-pre-move"]["port"] = "9999"
    mantle.update(containers=containers)
    result = rollback(mantle)
    assert result.returncode == 1
    assert "does not answer" in result.stderr


@pytest.mark.parametrize("change", [{"host": "quakecoregate"}, {"uid": 1000}])
def test_rollback_needs_root_on_mantle(mantle: Mantle, change: dict):
    mantle.switch_to_release()
    mantle.update(**change)
    result = rollback(mantle)
    assert result.returncode == 1
    assert "sudo on Mantle" in result.stderr
    assert mantle.calls_that_change_anything == []


def test_rollback_needs_the_saved_unit(mantle: Mantle):
    mantle.switch_to_release()
    (mantle.release / "previous-nzcvm_webapp.service").unlink()
    result = rollback(mantle)
    assert result.returncode == 1
    assert "previous-nzcvm_webapp.service" in result.stderr
    assert mantle.calls_that_change_anything == []
