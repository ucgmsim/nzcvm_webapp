"""The team's standard settings, and the tool that compares them."""

import subprocess
import sys
from pathlib import Path

import pytest

from nzcvm_webapp.nzcvm_webapp_backend import settings

COMPARE = Path(__file__).parents[2] / "tools" / "compare_standard.py"
STANDARD = Path(settings.__file__).with_name("standard_settings.yaml")


def test_standard_layers_are_the_teams():
    layers = settings.standard()["layers"]
    assert [layer["type"] for layer in layers] == [
        "clamp",
        "backus",
        "coastline",
        "offshore",
        "ely",
        "query",
    ]
    clamp = layers[0]
    assert clamp["clamps"]["vs"]["min"] == 500.0
    assert clamp["clamps"]["vs"]["floors"] == [{"elevation": 3000.0, "min": 1600.0}]
    assert clamp["clamps"]["qs"] == {
        "min": 0.05,
        "max": 0.05,
        "min_ref": "vs",
        "max_ref": "vs",
    }
    assert clamp["clamps"]["qp"] == {
        "min": 2.0,
        "max": 2.0,
        "min_ref": "qs",
        "max_ref": "qs",
    }
    assert (clamp["min_vp_vs_ratio"], clamp["max_vp_vs_ratio"]) == (1.73, 4.0)
    assert layers[1]["samples"] == 5
    assert layers[4]["depth_t"] == 350.0


def test_standard_is_a_new_copy_each_time():
    settings.standard()["layers"].clear()
    assert len(settings.standard()["layers"]) == 6


def test_data_folder_and_tag_come_from_the_environment(monkeypatch: pytest.MonkeyPatch):
    assert settings.data_root() == Path("/nzcvm")
    assert settings.data_tag() == "unknown"
    monkeypatch.setenv("NZCVM_DATA_ROOT", "/somewhere")
    monkeypatch.setenv("NZCVM_DATA_TAG", "v2026.12.6")
    assert settings.data_root() == Path("/somewhere")
    assert settings.data_tag() == "v2026.12.6"


def test_engine_version_is_the_installed_one():
    lock = Path(settings.__file__).with_name("requirements.lock").read_text()
    assert f"nzcvm=={settings.engine_version()} " in lock


@pytest.fixture
def workflow_repo(tmp_path: Path) -> Path:
    """Return a git repository that holds the standard settings as workflow does."""
    repo = tmp_path / "workflow"
    defaults = repo / "workflow/default_parameters/root/defaults.yaml"
    defaults.parent.mkdir(parents=True)
    defaults.write_text(
        "hf:\n  dt: 0.005\n" + STANDARD.read_text() + "velocity_model:\n  min_vs: 0.5\n"
    )
    for command in (
        ["init", "--quiet", "--initial-branch", "main"],
        ["add", "."],
        ["commit", "--quiet", "--message", "first"],
    ):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *command],
            cwd=repo,
            check=True,
        )
    return repo


def compare(repo: Path, revision: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, COMPARE, repo, revision],
        capture_output=True,
        text=True,
        check=False,
    )


def test_compare_reports_no_difference_for_the_same_section(workflow_repo: Path):
    result = compare(workflow_repo, "main")
    assert (result.returncode, result.stdout) == (0, "")


def test_compare_names_a_changed_value(workflow_repo: Path):
    defaults = workflow_repo / "workflow/default_parameters/root/defaults.yaml"
    defaults.write_text(
        defaults.read_text().replace("depth_t: 350.0", "depth_t: 400.0")
    )
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.org",
            "commit",
            "--quiet",
            "--all",
            "--message",
            "second",
        ],
        cwd=workflow_repo,
        check=True,
    )
    result = compare(workflow_repo, "main")
    assert result.returncode == 1
    assert "depth_t" in result.stdout
    assert "350.0" in result.stdout and "400.0" in result.stdout
    assert compare(workflow_repo, "main~1").returncode == 0


def test_compare_says_when_the_revision_is_unknown(workflow_repo: Path):
    result = compare(workflow_repo, "no-such-branch")
    assert result.returncode == 2
    assert "no-such-branch" in result.stderr
