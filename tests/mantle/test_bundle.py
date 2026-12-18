"""Check the copies of the data and of the release that go to Mantle."""

import functools
import gzip
import hashlib
import http.server
import os
import shutil
import stat
import subprocess
import threading
import zipfile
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
TAG = "v2026.12.6"


class Releases:
    """A folder served as the releases of ucgmsim/nzcvm are, with one release."""

    def __init__(self, folder: Path):
        self.folder = folder / TAG
        self.folder.mkdir(parents=True)
        self.put(
            "models",
            {"models/ep2020.zarr/zarr.json": "{}", "models/Basin.zarr/x/c/0": "mesh"},
        )
        self.put(
            "resources",
            {
                "resources/dem.zarr/zarr.json": "{}",
                "resources/coastline.wkb.gz": "coast",
            },
        )
        handler = functools.partial(QuietHandler, directory=str(folder))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()

    def put(self, kind: str, files: dict[str, str]) -> None:
        """Publish a zip of these files, and its checksum."""
        archive = self.folder / f"{kind}-{TAG}.zip"
        with zipfile.ZipFile(archive, "w") as opened:
            for name, content in files.items():
                opened.writestr(name, content)
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        archive.with_name(f"{archive.name}.sha256").write_text(
            f"{checksum}  {archive.name}\n"
        )

    def close(self) -> None:
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def releases(tmp_path: Path):
    serving = Releases(tmp_path / "upstream")
    yield serving
    serving.close()


def fetch(releases: Releases, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(DEPLOY / "fetch-data.sh"), *args],
        check=False,
        env={**os.environ, "NZCVM_RELEASES_URL": releases.url},
        capture_output=True,
        text=True,
        timeout=60,
    )


def files_in(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


def test_fetch_unpacks_checked_zips(releases: Releases, tmp_path: Path):
    dest = tmp_path / "data"
    result = fetch(releases, TAG, str(dest))
    assert result.returncode == 0, result.stderr
    assert files_in(dest) == [
        "models/Basin.zarr/x/c/0",
        "models/ep2020.zarr/zarr.json",
        "resources/coastline.wkb.gz",
        "resources/dem.zarr/zarr.json",
    ]
    assert "4 files" in result.stdout and TAG in result.stdout
    assert [p.name for p in tmp_path.iterdir() if "partial" in p.name] == []


def test_fetch_refuses_a_zip_that_does_not_match_its_checksum(
    releases: Releases, tmp_path: Path
):
    archive = releases.folder / f"resources-{TAG}.zip"
    archive.write_bytes(archive.read_bytes() + b"more")
    dest = tmp_path / "data"
    result = fetch(releases, TAG, str(dest))
    assert result.returncode != 0
    assert f"resources-{TAG}.zip" in result.stderr + result.stdout
    assert sorted(p.name for p in tmp_path.iterdir()) == ["upstream"]


@pytest.mark.parametrize(
    "name",
    ["../outside.txt", "/tmp/outside.txt", "other/file", "models/../../outside.txt"],
)
def test_fetch_refuses_a_file_that_would_land_outside(
    releases: Releases, tmp_path: Path, name: str
):
    releases.put("models", {"models/ep2020.zarr/zarr.json": "{}", name: "x"})
    dest = tmp_path / "data"
    result = fetch(releases, TAG, str(dest))
    assert result.returncode != 0
    assert "models" in result.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == ["upstream"]
    assert not (tmp_path / "outside.txt").exists()
    assert not Path("/tmp/outside.txt").exists()


def test_fetch_refuses_a_link_in_a_zip(releases: Releases, tmp_path: Path):
    archive = releases.folder / f"models-{TAG}.zip"
    with zipfile.ZipFile(archive, "w") as opened:
        opened.writestr("models/ep2020.zarr/zarr.json", "{}")
        link = zipfile.ZipInfo("models/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        opened.writestr(link, "/etc/passwd")
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(f"{archive.name}.sha256").write_text(
        f"{checksum}  {archive.name}\n"
    )
    dest = tmp_path / "data"
    result = fetch(releases, TAG, str(dest))
    assert result.returncode != 0
    assert "link" in result.stderr
    assert not dest.exists()


def test_fetch_refuses_an_existing_destination(releases: Releases, tmp_path: Path):
    dest = tmp_path / "data"
    dest.mkdir()
    (dest / "keep.txt").write_text("mine")
    result = fetch(releases, TAG, str(dest))
    assert result.returncode != 0
    assert "already exists" in result.stderr
    assert files_in(dest) == ["keep.txt"]


def test_fetch_failure_leaves_no_destination(releases: Releases, tmp_path: Path):
    (releases.folder / f"resources-{TAG}.zip").unlink()
    dest = tmp_path / "data"
    result = fetch(releases, TAG, str(dest))
    assert result.returncode != 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["upstream"]


@pytest.mark.parametrize(
    "tag", ["main", "2026.12.6", "v2026.12", "vm-data-tip", "v1.2.3/../x", ""]
)
def test_fetch_needs_a_release_tag(releases: Releases, tmp_path: Path, tag: str):
    result = fetch(releases, tag, str(tmp_path / "data"))
    assert result.returncode == 2
    assert "Usage" in result.stderr


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A copy of the release files that a test may change."""
    folder = tmp_path / "source"
    shutil.copytree(DEPLOY, folder)
    (folder / f"releases/{RELEASE_ID}/data.sha256").write_text(
        f"{'b' * 64}  ./resources/dem.zarr/zarr.json\n"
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
