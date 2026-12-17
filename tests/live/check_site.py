#!/usr/bin/env python3
"""Save what a running NZCVM site serves, and compare it with a later state.

Run it with ``uv run --no-project --with h5py --with numpy``. Every command
prints one line per difference and exits with 1 if there is any.
"""

import argparse
import io
import json
import sys
import time
import urllib.error
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

PAGE = "index.html"
MODEL_LIST = "model-versions/list"
# Mantle's processor may round the last bit of a 32-bit float differently.
RELATIVE_TOLERANCE = 1e-6
# Cloudflare refuses Python's default name for itself.
HEADERS = {"User-Agent": "site-check/1.0"}


class LocalFiles(HTMLParser):
    """Collect the scripts and styles that a page loads from its own site."""

    def __init__(self) -> None:
        super().__init__()
        self.names: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Note the file that a script or stylesheet tag names."""
        values = dict(attrs)
        name = None
        if tag == "script":
            name = values.get("src")
        elif tag == "link" and values.get("rel") == "stylesheet":
            name = values.get("href")
        if name and "//" not in name:
            self.names.append(name)


def fetch(url: str) -> bytes | None:
    """Return what an address serves, or None if it has no such file."""
    request = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def fetch_site(url: str) -> dict[str, bytes | None]:
    """Fetch the page, its own files, the model list and the outlines."""
    page = fetch(url)
    models = fetch(urljoin(url, MODEL_LIST))
    if page is None or models is None:
        sys.exit(f"{url} does not serve the app.")
    parser = LocalFiles()
    parser.feed(page.decode())
    outlines = [
        f"geojson/{model['geojson_file']}"
        for model in json.loads(models)["model_versions"]
    ]
    items: dict[str, bytes | None] = {PAGE: page, MODEL_LIST: models}
    for name in parser.names + outlines:
        items[name] = fetch(urljoin(url, name))
    return items


def content(data: bytes) -> object:
    """Return parsed JSON, whose key order has no meaning, or the bytes."""
    try:
        return json.loads(data)
    except ValueError:
        return data


def save(url: str, folder: Path) -> list[str]:
    """Save a site in a new folder, unless a file that it names is missing."""
    items = fetch_site(url)
    missing = [f"{name}: not served" for name, data in items.items() if data is None]
    if not missing:
        folder.mkdir(parents=True)
        for name, data in items.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data or b"")
        print(f"Saved {len(items)} items from {url} in {folder}.")
    return missing


def compare(url: str, folder: Path) -> list[str]:
    """List the items that differ between a site and a saved one."""
    items = fetch_site(url)
    saved = {
        str(path.relative_to(folder)): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }
    differences = []
    for name in sorted(saved.keys() | items.keys()):
        now = items.get(name)
        if now is None:
            differences.append(f"{name}: no longer served")
        elif name not in saved:
            differences.append(f"{name}: not in the saved site")
        elif content(now) != content(saved[name]):
            differences.append(f"{name}: changed")
    if not differences:
        print(f"{len(items)} items are equal.")
    return differences


def generate_model(
    url: str,
    folder: Path,
    version: str = "2p09",
    extent: float = 20,
    depth: float = 10,
    every: float = 2,
) -> list[str]:
    """Request a model, a small one unless told otherwise, and extract it."""
    config = json.loads(Path(__file__).with_name("small_model.json").read_text())
    config["MODEL_VERSION"] = version.replace("p", ".", 1)
    config |= {"EXTENT_X": extent, "EXTENT_Y": extent, "EXTENT_ZMAX": depth}
    runs = urljoin(url, "run-nzcvm")
    began = time.monotonic()
    try:
        status, body = send(f"{runs}/start", config)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        # Release 20261218 answers the request itself with the zip.
        status, body = send(runs, config)
    if status == 202:
        run = f"{runs}/{json.loads(body)['id']}"
        state = wait_for_run(run, every)
        if state != "done":
            return [f"{version}: the run is {state}"]
        body = fetch(f"{run}/download") or b""
    folder.mkdir(parents=True)
    # Release 20261218 made its zips with LZMA, which unzip cannot read.
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        archive.extractall(folder)
        print(
            f"{version}: {', '.join(archive.namelist())} in {folder},"
            f" {len(body) / 1e6:.1f} MB after {time.monotonic() - began:.0f} s"
        )
    return []


def send(url: str, config: dict) -> tuple[int, bytes]:
    """Post a configuration, and return the answer's status and body."""
    request = urllib.request.Request(
        url,
        data=json.dumps(config).encode(),
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        return response.status, response.read()


def wait_for_run(run: str, every: float) -> str:
    """Check on a run until it has ended, and return its last state."""
    while True:
        try:
            answer = fetch(run)
        except urllib.error.URLError as error:
            print(f"A check was not answered: {error}")
        else:
            state = json.loads(answer)["state"] if answer is not None else "unknown"
            if state not in {"queued", "running"}:
                return state
        time.sleep(every)


def read_model(folder: Path) -> dict:
    """Read every dataset of the model in a folder."""
    import h5py

    datasets = {}

    def read(name: str, item: h5py.Group | h5py.Dataset) -> None:
        if isinstance(item, h5py.Dataset):
            datasets[name] = item[()]

    with h5py.File(folder / "velocity_model.h5") as model:
        model.visititems(read)
    return datasets


def compare_models(one: Path, two: Path) -> list[str]:
    """List the datasets that differ by more than rounding."""
    import numpy as np

    first, second = read_model(one), read_model(two)
    differences = []
    identical = True
    for name in sorted(first.keys() | second.keys()):
        if name not in first or name not in second:
            differences.append(f"{name}: only in {one if name in first else two}")
            continue
        a, b = first[name], second[name]
        if a.shape != b.shape or a.dtype != b.dtype:
            differences.append(f"{name}: {a.dtype}{a.shape}, not {b.dtype}{b.shape}")
            continue
        if np.array_equal(a, b, equal_nan=True):
            continue
        identical = False
        tolerance = RELATIVE_TOLERANCE if np.issubdtype(a.dtype, np.floating) else 0
        close = np.isclose(a, b, rtol=tolerance, atol=0, equal_nan=True)
        if not close.all():
            differences.append(f"{name}: {np.count_nonzero(~close)} values differ")
    if not differences:
        equality = "bit-identical" if identical else "equal within rounding"
        print(f"{len(first)} datasets are {equality}.")
    return differences


def main() -> None:
    """Run one of the four commands."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for name, function in (
        ("save", save),
        ("compare", compare),
        ("model", generate_model),
    ):
        command = commands.add_parser(name, help=function.__doc__)
        command.add_argument("url", help="address of the app, ending in /")
        command.add_argument("folder", type=Path)
        command.set_defaults(run=lambda a, f=function: f(a.url, a.folder))
        if name == "model":
            command.add_argument("--version", default="2p09")
            command.add_argument("--extent", type=float, default=20, help="km")
            command.add_argument("--depth", type=float, default=10, help="km")
            command.add_argument("--every", type=float, default=2, help="seconds")
            command.set_defaults(
                run=lambda a: generate_model(
                    a.url, a.folder, a.version, a.extent, a.depth, a.every
                )
            )
    command = commands.add_parser("compare-models", help=compare_models.__doc__)
    command.add_argument("one", type=Path)
    command.add_argument("two", type=Path)
    command.set_defaults(run=lambda a: compare_models(a.one, a.two))
    arguments = parser.parse_args()
    differences = arguments.run(arguments)
    print(*differences, sep="\n", end="\n" if differences else "")
    sys.exit(1 if differences else 0)


if __name__ == "__main__":
    main()
