#!/usr/bin/env python3
"""Use a running site as a person would, in the installed Chrome.

Run it with ``uv run --no-project --with playwright --with h5py``. It generates one small
model with the page's own button, and stops at the first thing that is wrong.
"""

import argparse
import json
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urljoin

import h5py
from playwright.sync_api import expect, sync_playwright

BASIN = "path.leaflet-interactive[stroke='#ba0045']"
OTHER_SHAPES = "path.leaflet-interactive:not([stroke='#ba0045'])"
STATIONS = b"172.63 -43.53 AAA\n174.77 -41.28 BBB\n"


def check_page(url: str) -> None:
    """Check the page's list, map and upload panel, and generate a model."""
    request = urllib.request.Request(
        urljoin(url, "model-versions/list"), headers={"User-Agent": "site-check/1.0"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        models = json.load(response)["model_versions"]
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome")
        page = chrome.new_page(viewport={"width": 1400, "height": 1000})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        options = page.locator("#model-version option")
        expect(options).to_have_text([m["display_version"] for m in models])
        (default,) = [m["geojson_file"] for m in models if m["default"]]
        expect(page.locator("#model-version")).to_have_value(default)
        expect(page.locator("label[for=min-vs]")).to_have_text("Min Vs (km/s):")
        expect(page.locator(BASIN).first).to_be_visible()
        page.select_option("#model-version", label="2.09 no basin")
        expect(page.locator(BASIN)).to_have_count(0)
        page.select_option("#model-version", label="3.01 EP2020")
        expect(page.locator(BASIN).first).to_be_visible()
        print(f"The page lists {len(models)} versions and draws their outlines.")

        before = page.locator(OTHER_SHAPES).count()
        page.set_input_files(
            "#location-file-input",
            files=[{"name": "s.ll", "mimeType": "text/plain", "buffer": STATIONS}],
        )
        expect(page.locator(OTHER_SHAPES)).to_have_count(before + 2)
        print("Uploaded locations appear on the map.")

        for field, value in (
            ("extent-x", "20"),
            ("extent-y", "20"),
            ("extent-zmax", "10"),
        ):
            page.fill(f"#{field}", value)
        with page.expect_download(timeout=600_000) as download:
            page.click("#generateBtn")
        expect(page.locator("#status-message")).to_have_class("status-green")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / download.value.suggested_filename
            download.value.save_as(path)
            subprocess.run(["unzip", "-tqq", str(path)], check=True)
            print(f"The button delivered {path.name}, and unzip can open it.")
            with zipfile.ZipFile(path) as archive:
                model = archive.extract("velocity_model.h5", folder)
            with h5py.File(model) as opened:
                delivered = opened["properties/vs"].shape
        shown = tuple(
            int(page.inner_text(f"#grid-n{axis}-display span").replace(",", ""))
            for axis in "zyx"
        )
        if shown != delivered:
            raise SystemExit(f"The page shows the grid {shown}; it got {delivered}.")
        print(f"The model has the grid that the page shows: {delivered}.")
        chrome.close()
    if errors:
        raise SystemExit(f"The page's scripts failed: {errors}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="address of the app, ending in /")
    check_page(parser.parse_args().url)
