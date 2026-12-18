#!/usr/bin/env python3
"""Save what a running NZCVM site serves, and compare it with a later state.

Run it with ``uv run --no-project --with h5py --with numpy``, and ``--with zarr``
to compare Zarr stores. Every command prints one line per difference and exits
with 1 if there is any.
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
SETTINGS = "api/settings"
OUTLINES = "api/outlines"
# What release 20261219, with the engine before this one, has in their place.
MODEL_LIST = "model-versions/list"
# Where a small model is generated, unless the caller says otherwise.
CHRISTCHURCH = {"origin_lat": -43.53, "origin_lon": 172.63}
SITES = [
    {"longitude": 172.63, "latitude": -43.53, "site": "CHCH"},
    {"longitude": 174.77, "latitude": -41.28, "site": "WGTN"},
]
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
    """Fetch the page, its own files, and what its backend says about itself."""
    page = fetch(url)
    settings = fetch(urljoin(url, SETTINGS))
    models = None if settings else fetch(urljoin(url, MODEL_LIST))
    if page is None or (settings is None and models is None):
        sys.exit(f"{url} does not serve the app.")
    parser = LocalFiles()
    parser.feed(page.decode())
    items: dict[str, bytes | None] = {PAGE: page}
    if settings:
        items[SETTINGS] = settings
        others = [OUTLINES]
    else:
        items[MODEL_LIST] = models
        others = [
            f"geojson/{model['geojson_file']}"
            for model in json.loads(models)["model_versions"]
        ]
    for name in parser.names + others:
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


def model_request(
    start: dict, purpose: str, output_format: str | None, extent: float, depth: float
) -> dict:
    """Build a request from a site's start values, for a small model."""
    shared = ("basins", "min_vs", "taper", "offshore", "averaging")
    request = {"purpose": purpose, **{key: start[key] for key in shared}}
    request |= start[purpose]
    if purpose == "profiles":
        request["sites"] = SITES
    else:
        request |= CHRISTCHURCH | {
            "rotation": start["rotation"],
            "extent_x_km": extent,
            "extent_y_km": extent,
            "depth_km": depth,
        }
    if output_format:
        request["format"] = output_format
    return request


def generate_model(
    url: str,
    folder: Path,
    purpose: str = "general",
    output_format: str | None = None,
    extent: float = 20,
    depth: float = 10,
    every: float = 2,
) -> list[str]:
    """Request a model, a small one unless told otherwise, and extract it."""
    settings = fetch(urljoin(url, SETTINGS))
    if settings is None:
        return [f"{url} has no {SETTINGS}: it does not run the nzcvm engine."]
    start = json.loads(settings)["start"]
    request = model_request(start, purpose, output_format, extent, depth)
    kind = f"{purpose} ({request['format']})"
    runs = urljoin(url, "api/runs")
    began = time.monotonic()
    try:
        _, body = send(runs, request)
    except urllib.error.HTTPError as error:
        try:
            sentence = json.loads(error.read())["error"]
        except (ValueError, KeyError):
            sentence = error.reason
        return [f"{kind}: the run was not started (status {error.code}): {sentence}"]
    run = f"{runs}/{json.loads(body)['id']}"
    state = wait_for_run(run, every)
    if state != "done":
        return [f"{kind}: the run is {state}"]
    generated = time.monotonic() - began
    body = fetch(f"{run}/download") or b""
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        outside = [
            name
            for name in archive.namelist()
            if name.startswith("/") or ".." in Path(name).parts
        ]
        if outside:
            return [f"{kind}: the zip names files outside its folder: {outside}"]
        folder.mkdir(parents=True)
        archive.extractall(folder)
        names = archive.namelist()
    print(
        f"{kind}: {len(names)} files in {folder}, {len(body) / 1e6:.1f} MB,"
        f" generated in {generated:.0f} s, here after {time.monotonic() - began:.0f} s"
    )
    return []


def send(url: str, request: dict) -> tuple[int, bytes]:
    """Post a request, and return the answer's status and body."""
    posted = urllib.request.Request(
        url,
        data=json.dumps(request).encode(),
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(posted, timeout=600) as response:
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
    """Read every dataset of the model in a folder, whatever its format."""
    import h5py
    import numpy as np

    datasets = {}
    # NetCDF and sfile outputs, and the old engine's velocity_model.h5.
    for file in sorted([*folder.glob("*.h5"), *folder.glob("*.sfile")]):

        def read(name: str, item: h5py.Group | h5py.Dataset) -> None:
            if isinstance(item, h5py.Dataset):
                datasets[name] = item[()]

        with h5py.File(file) as model:
            model.visititems(read)
    for file in sorted(folder.glob("emod3d/*3dfile.?")):
        datasets[f"emod3d/{file.name}"] = np.fromfile(file, dtype="f4")
    for file in sorted(folder.glob("*.csv")):
        datasets[file.name] = np.array(file.read_text().splitlines())
    for store in sorted(folder.glob("*.zarr")):
        import zarr

        for name, array in zarr.open_group(store, mode="r").arrays():
            datasets[f"{store.name}/{name}"] = array[...]
        for path, group in zarr.open_group(store, mode="r").groups():
            for sub, inner in group.groups():
                for name, array in inner.arrays():
                    datasets[f"{store.name}/{path}/{sub}/{name}"] = array[...]
    return datasets


def compare_models(one: Path, two: Path) -> list[str]:
    """List the datasets that differ by more than rounding."""
    import numpy as np

    first, second = read_model(one), read_model(two)
    differences = [
        f"{folder}: no model"
        for folder, read in ((one, first), (two, second))
        if not read
    ]
    identical = True
    for name in sorted(first.keys() | second.keys()):
        if name not in first or name not in second:
            differences.append(f"{name}: only in {one if name in first else two}")
            continue
        a, b = first[name], second[name]
        if a.shape != b.shape or a.dtype != b.dtype:
            differences.append(f"{name}: {a.dtype}{a.shape}, not {b.dtype}{b.shape}")
            continue
        numbers = np.issubdtype(a.dtype, np.number)
        if np.array_equal(a, b, equal_nan=numbers):
            continue
        identical = False
        if not numbers:
            differences.append(f"{name}: {np.count_nonzero(a != b)} lines differ")
            continue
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
            purposes = ("general", "emod3d", "sw4", "profiles")
            command.add_argument("--purpose", default="general", choices=purposes)
            command.add_argument("--format", help="if not the purpose's first")
            command.add_argument("--extent", type=float, default=20, help="km")
            command.add_argument("--depth", type=float, default=10, help="km")
            command.add_argument("--every", type=float, default=2, help="seconds")
            command.set_defaults(
                run=lambda a: generate_model(
                    a.url, a.folder, a.purpose, a.format, a.extent, a.depth, a.every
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
