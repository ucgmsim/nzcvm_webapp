#!/usr/bin/env python3
"""Use a running site as a person would, in the installed Chrome.

Run it with ``uv run --no-project --with playwright --with h5py``. It chooses
every purpose, generates a general model and profiles with the page's own
button, and stops at the first thing that is wrong.

With ``--old-page FOLDER`` it instead opens the page of the release before, from
that folder, against the site, as if it had been open during the update, and
checks that the page asks its user to reload.
"""

import argparse
import math
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import h5py
from playwright.sync_api import Page, Route, expect, sync_playwright

BASIN = "path.leaflet-interactive[stroke='#ba0045']"
STATIONS = b"172.63 -43.53 AAA\n174.77 -41.28 BBB\n"
RELOAD = "This page is out of date. Reload it."


def metres_between(one: list[float], other: list[float]) -> float:
    """Return the distance between two [longitude, latitude] on the earth."""
    lon1, lat1, lon2, lat2 = map(math.radians, (*one, *other))
    haversine = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(math.sqrt(haversine))


def wait_for_preview(page: Page) -> dict:
    """Wait until the page shows the preview of its form, and return it."""
    expect(page.locator("#generateBtn")).to_be_enabled(timeout=60_000)
    return page.evaluate("window.lastPreview")


def generate(page: Page, folder: Path) -> list[str]:
    """Generate with the page's button, and extract the zip into a folder."""
    with page.expect_download(timeout=600_000) as download:
        page.click("#generateBtn")
    expect(page.locator("#status-message")).to_have_class("status-green")
    path = folder / download.value.suggested_filename
    download.value.save_as(path)
    subprocess.run(["unzip", "-tqq", str(path)], check=True)
    with zipfile.ZipFile(path) as archive:
        archive.extractall(folder)
        names = archive.namelist()
    print(f"The button delivered {path.name}, and unzip can open it: {names}")
    return names


def check_page(url: str) -> None:
    """Check the page's form, map and upload panel, and generate two models."""
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome")
        page = chrome.new_page(viewport={"width": 1400, "height": 1000})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        wait_for_preview(page)
        expect(page.locator("input[name=purpose][value=general]")).to_be_checked()
        expect(page.locator(BASIN).first).to_be_visible()
        outlines = page.locator(BASIN).count()
        page.uncheck("#basins")
        expect(page.locator(BASIN)).to_have_count(0)
        page.check("#basins")
        expect(page.locator(BASIN)).to_have_count(outlines)
        print(f"The page draws {outlines} basins, and hides them without basins.")
        expect(page.locator("#engine-version")).to_contain_text("nzcvm")

        for purpose in ("emod3d", "sw4", "general"):
            page.check(f"input[name=purpose][value={purpose}]")
            seen = wait_for_preview(page)
            if not seen["points"] or not seen["footprint"]:
                raise SystemExit(f"The preview for {purpose} is empty: {seen}")
            shown = page.inner_text("#grid-dims-display span")
            print(f"{purpose}: {shown}; {page.inner_text('#grid-total-display span')}")

        # A small box, turned, so that the page's rectangle and the engine's
        # footprint can be compared: flat-earth arithmetic is good to 300 m
        # here. The footprint reaches one cell beyond the last points, so the
        # cells are small.
        for field, value in (
            ("origin-lat", "-43.53"),
            ("origin-lon", "172.63"),
            ("extent-x", "20"),
            ("extent-y", "20"),
            ("rotation", "30"),
            ("depth-km", "10"),
            ("spacing-xy-m", "100"),
        ):
            page.fill(f"#{field}", value)
        seen = wait_for_preview(page)
        drawn = page.evaluate(
            "rectangle.getLatLngs()[0].map(corner => [corner.lng, corner.lat])"
        )
        # The footprint's ring has its corners among its points.
        apart = [
            min(metres_between(corner, point) for point in seen["footprint"])
            for corner in drawn
        ]
        if len(drawn) != 4 or max(apart) > 300:
            raise SystemExit(
                f"The rectangle {drawn} is {apart} m from the footprint's corners."
            )
        print(f"The rectangle and the engine's footprint agree to {max(apart):.0f} m.")

        with tempfile.TemporaryDirectory() as folder:
            names = generate(page, Path(folder))
            if sorted(names) != ["model.h5", "nzcvm.toml"]:
                raise SystemExit(f"A general model's zip holds {names}.")
            with h5py.File(Path(folder) / "model.h5") as model:
                delivered = list(model["qualities/grid/vs"].shape)
        (grid,) = seen["grids"]
        if delivered != [grid["nx"], grid["ny"], grid["nz"]]:
            raise SystemExit(f"The page shows the grid {grid}; it got {delivered}.")
        print(f"The model has the grid that the page shows: {delivered}.")

        page.check("input[name=purpose][value=profiles]")
        expect(page.locator(".field-error[data-for=sites]")).to_have_text(
            "Upload a file of sites first."
        )
        page.set_input_files(
            "#location-file-input",
            files=[{"name": "s.ll", "mimeType": "text/plain", "buffer": STATIONS}],
        )
        seen = wait_for_preview(page)
        expect(page.locator("#sites-summary")).to_have_text("2 sites")
        with tempfile.TemporaryDirectory() as folder:
            names = generate(page, Path(folder))
            rows = (Path(folder) / "profiles.csv").read_text().splitlines()
        if len(rows) - 1 != seen["points"] or "AAA" not in rows[1]:
            raise SystemExit(
                f"The profiles have {len(rows) - 1} rows, not {seen['points']}."
            )
        print(f"Profiles at the uploaded sites: {len(rows) - 1} rows.")
        chrome.close()
    if errors:
        raise SystemExit(f"The page's scripts failed: {errors}")


def check_old_page(url: str, old_page: Path) -> None:
    """Check that the page of the release before is told to reload."""
    kinds = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
    version = {
        "version": "2p09",
        "display_version": "2.09",
        "geojson_file": "2p09_basins.geojson",
        "default": True,
    }

    def answer(route: Route) -> None:
        if not route.request.url.startswith(url):
            route.continue_()
            return
        path = urlparse(route.request.url).path.removeprefix(urlparse(url).path)
        file = old_page / (path or "index.html")
        if path == "model-versions/list":
            # What that page had loaded before the update.
            route.fulfill(json={"model_versions": [version]})
        elif path.startswith("geojson/"):
            route.fulfill(json={"type": "FeatureCollection", "features": []})
        elif file.is_file() and file.suffix in kinds:
            route.fulfill(body=file.read_bytes(), content_type=kinds[file.suffix])
        else:
            # Everything else reaches the site: the request for a model.
            route.continue_()

    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome")
        page = chrome.new_page(viewport={"width": 1400, "height": 1000})
        page.route("**/*", answer)
        page.goto(url)
        expect(page.locator("#model-version option")).to_have_text(["2.09"])
        for field, value in (("extent-x", "20"), ("extent-y", "20")):
            page.fill(f"#{field}", value)
        page.click("#generateBtn")
        status = page.locator("#status-message")
        expect(status).to_have_class("status-red")
        expect(status).to_contain_text(RELOAD)
        print(f"The page of the release before says: {status.inner_text()}")
        chrome.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="address of the app, ending in /")
    parser.add_argument(
        "--old-page", type=Path, help="a folder with the page of the release before"
    )
    arguments = parser.parse_args()
    if arguments.old_page:
        check_old_page(arguments.url, arguments.old_page)
    else:
        check_page(arguments.url)
