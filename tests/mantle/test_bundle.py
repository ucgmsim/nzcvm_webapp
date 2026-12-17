"""Check the copies of the data and of the release that go to Mantle."""

import gzip
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import BACKEND_ID, DEPLOY, FRONTEND_ID, RELEASE_ID

BUNDLE_FILES = {
    "compose.yml",
    "container-service.sh",
    "data.sha256",
    "deployment.env",
    "images.tar.gz",
    "install-public.sh",
    "nzcvm_webapp.service",
    "rollback-public.sh",
}
OLD_CONTENT = "tomography: [old]\n"


def git(repository: Path, *args: str) -> str:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.org"]
    return subprocess.run(
        ["git", "-C", str(repository), *identity, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def commit(repository: Path, files: dict[str, str]) -> str:
    for name, content in files.items():
        (repository / name).write_text(content)
    git(repository, "add", "--all")
    git(repository, "commit", "--quiet", "-m", "change")
    return git(repository, "rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A data repository whose branch tip is newer than the commit we want."""
    folder = tmp_path / "upstream"
    folder.mkdir()
    git(folder, "init", "--quiet", "--initial-branch=main")
    return folder


def fetch(repository: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(DEPLOY / "fetch-data.sh"), *args],
        check=False,
        env={**os.environ, "NZCVM_DATA_URL": str(repository)},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_fetch_checks_out_the_commit_without_git(repository: Path, tmp_path: Path):
    old = commit(repository, {"nzcvm_registry.yaml": OLD_CONTENT})
    commit(repository, {"nzcvm_registry.yaml": "tomography: [new]\n"})
    dest = tmp_path / "data"
    result = fetch(repository, old, str(dest))
    assert result.returncode == 0, result.stderr
    assert (dest / "nzcvm_registry.yaml").read_text() == OLD_CONTENT
    assert not (dest / ".git").exists()


def test_fetch_refuses_an_existing_destination(repository: Path, tmp_path: Path):
    old = commit(repository, {"nzcvm_registry.yaml": OLD_CONTENT})
    dest = tmp_path / "data"
    dest.mkdir()
    (dest / "mine.txt").write_text("keep")
    result = fetch(repository, old, str(dest))
    assert result.returncode != 0
    assert str(dest) in result.stderr
    assert [p.name for p in dest.iterdir()] == ["mine.txt"]


def test_fetch_failure_leaves_no_destination(repository: Path, tmp_path: Path):
    commit(repository, {"nzcvm_registry.yaml": OLD_CONTENT})
    dest = tmp_path / "data"
    result = fetch(repository, "0" * 40, str(dest))
    assert result.returncode != 0
    assert "0" * 40 in result.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == ["upstream"]


@pytest.mark.parametrize("reference", ["main", "f8fc1c9"])
def test_fetch_needs_a_full_commit(repository: Path, tmp_path: Path, reference: str):
    commit(repository, {"nzcvm_registry.yaml": OLD_CONTENT})
    result = fetch(repository, reference, str(tmp_path / "data"))
    assert result.returncode == 2
    assert "Usage" in result.stderr


def test_fetch_refuses_unresolved_lfs_pointers(repository: Path, tmp_path: Path):
    pointer = (
        "version https://git-lfs.github.com/spec/v1\n"
        f"oid sha256:{'a' * 64}\nsize 123456\n"
    )
    broken = commit(
        repository, {"nzcvm_registry.yaml": OLD_CONTENT, "ep2020.h5": pointer}
    )
    dest = tmp_path / "data"
    result = fetch(repository, broken, str(dest))
    assert result.returncode != 0
    assert "ep2020.h5" in result.stderr
    assert not dest.exists()


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A copy of the release files that a test may change."""
    folder = tmp_path / "source"
    shutil.copytree(DEPLOY, folder)
    (folder / f"releases/{RELEASE_ID}/data.sha256").write_text(
        f"{'b' * 64}  ./nzcvm_registry.yaml\n"
    )
    return folder


def make_bundle(
    source: Path, dest: Path, images: tuple[str, ...] = (BACKEND_ID, FRONTEND_ID)
) -> subprocess.CompletedProcess:
    """Make a bundle with a Docker that has only these images."""
    commands = source.parent / "bin"
    commands.mkdir()
    docker = commands / "docker"
    docker.write_text(
        '#!/bin/sh\ncase "$1 $2" in\n'
        f'"image inspect") case "{" ".join(images)}" in *"$5"*) echo "$5" ;;'
        ' *) echo "No such image: $5" >&2; exit 1 ;; esac ;;\n'
        '"image save") shift 2; echo "$@" ;;\n*) exit 9 ;;\nesac\n'
    )
    docker.chmod(0o755)
    return subprocess.run(
        ["bash", str(source / "make-bundle.sh"), RELEASE_ID, str(dest)],
        check=False,
        env={"PATH": f"{commands}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )


def test_bundle_lists_exactly_the_release_files(source: Path, tmp_path: Path):
    dest = tmp_path / "bundle"
    result = make_bundle(source, dest)
    assert result.returncode == 0, result.stderr
    listed = [
        line.split()[1] for line in (dest / "SHA256SUMS").read_text().splitlines()
    ]
    assert sorted(listed) == sorted(BUNDLE_FILES)
    assert {p.name for p in dest.iterdir()} == BUNDLE_FILES | {"SHA256SUMS"}
    check = ["sha256sum", "--check", "--quiet", "SHA256SUMS"]
    assert subprocess.run(check, check=False, cwd=dest).returncode == 0


@pytest.mark.parametrize("name", ["nzcvm_webapp.service", "deployment.env"])
def test_bundle_refuses_mismatched_release(source: Path, tmp_path: Path, name: str):
    changed = source / "releases" / RELEASE_ID / name
    # One mention is enough: every line must name this release.
    changed.write_text(changed.read_text().replace(RELEASE_ID, "20990101", 1))
    dest = tmp_path / "bundle"
    result = make_bundle(source, dest)
    assert result.returncode != 0
    assert name in result.stderr
    assert not dest.exists()


def test_bundle_refuses_a_missing_file(source: Path, tmp_path: Path):
    (source / f"releases/{RELEASE_ID}/data.sha256").unlink()
    dest = tmp_path / "bundle"
    result = make_bundle(source, dest)
    assert result.returncode != 0
    assert "data.sha256" in result.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bin", "source"]


def test_bundle_holds_the_two_pinned_images(source: Path, tmp_path: Path):
    dest = tmp_path / "bundle"
    assert make_bundle(source, dest).returncode == 0
    saved = gzip.decompress((dest / "images.tar.gz").read_bytes()).decode()
    assert saved.split() == [BACKEND_ID, FRONTEND_ID]


def test_bundle_refuses_a_missing_image(source: Path, tmp_path: Path):
    dest = tmp_path / "bundle"
    result = make_bundle(source, dest, images=(FRONTEND_ID,))
    assert result.returncode != 0
    assert BACKEND_ID in result.stderr
    assert not dest.exists()


def test_bundle_refuses_an_existing_destination(source: Path, tmp_path: Path):
    dest = tmp_path / "bundle"
    dest.mkdir()
    result = make_bundle(source, dest)
    assert result.returncode != 0
    assert str(dest) in result.stderr
    assert list(dest.iterdir()) == []
