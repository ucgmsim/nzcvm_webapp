"""Use the real page in Chrome, with stand-in answers for the backend.

The page loads its map library from the internet, as it does for its users.
"""

import time
from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright
from stand_in_site import FOOTPRINT, PREVIEW, RUN_ID, StandInSite

# The page checks on a run this often here; every few seconds for its users.
INTERVAL_MS = 50
GIVE_UP_MS = 1500
# How long the page waits after a change before it asks for a preview.
PREVIEW_DELAY_MS = 100
STATIONS = b"172.63 -43.53 AAA\n174.77 -41.28 B;B\n173.0 -42.0\n"
AREA = {"origin_lat", "origin_lon", "rotation", "extent_x_km", "extent_y_km"}
SHARED = {"purpose", "basins", "min_vs", "taper", "offshore", "averaging", "format"}
KEYS = {
    "general": AREA | SHARED | {"depth_km", "spacing_xy_m", "spacing_z_m"},
    "emod3d": AREA | SHARED | {"depth_km", "spacing_m", "topography"},
    "sw4": AREA
    | SHARED
    | {"depth_km", "finest_spacing_m", "doubling_depths_km", "vs_floor"},
    "profiles": SHARED | {"depth_m", "spacing_z_m", "sites"},
}
OUTLINES = "path.leaflet-interactive[stroke='#ba0045']"


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome")
        yield chrome
        chrome.close()


@pytest.fixture
def site() -> Iterator[StandInSite]:
    running = StandInSite()
    yield running
    running.close()


@pytest.fixture
def page(browser: Browser, site: StandInSite) -> Iterator[Page]:
    context = browser.new_context(
        viewport={"width": 1400, "height": 1000},
        permissions=["clipboard-read", "clipboard-write"],
    )
    opened = context.new_page()
    opened.script_errors = []
    opened.on("pageerror", lambda error: opened.script_errors.append(str(error)))
    opened.add_init_script(
        f"window.NZCVM_CHECK_INTERVAL_MS = {INTERVAL_MS};"
        f"window.NZCVM_GIVE_UP_MS = {GIVE_UP_MS};"
        f"window.NZCVM_PREVIEW_DELAY_MS = {PREVIEW_DELAY_MS};"
    )
    opened.goto(site.url)
    expect(opened.locator("path.leaflet-interactive").first).to_be_visible()
    # The first preview has arrived.
    expect(opened.locator("#generateBtn")).to_be_enabled()
    yield opened
    context.close()


def generate(page: Page) -> None:
    page.click("#generateBtn")


def choose(page: Page, purpose: str) -> None:
    page.check(f"input[name=purpose][value={purpose}]")


def change(page: Page, field: str, value: str) -> None:
    page.fill(f"#{field}", value)


def upload_sites(page: Page) -> None:
    page.set_input_files(
        "#location-file-input",
        files=[{"name": "s.ll", "mimeType": "text/plain", "buffer": STATIONS}],
    )


def status(page: Page):
    return page.locator("#status-message")


def error_at(page: Page, key: str):
    return page.locator(f".field-error[data-for={key}]")


def last_preview(site: StandInSite) -> dict:
    return site.previews_after(3 * PREVIEW_DELAY_MS / 1000)[-1]


def test_page_loads_without_script_errors(page: Page):
    assert page.script_errors == []


def test_form_starts_with_the_servers_values(page: Page, site: StandInSite):
    expect(page.locator("input[name=purpose][value=general]")).to_be_checked()
    for field, value in (
        ("extent-x", 200),
        ("extent-y", 200),
        ("rotation", 0),
        ("depth-km", 30),
        ("spacing-xy-m", 400),
        ("spacing-z-m", 400),
        ("min-vs", 500),
    ):
        assert float(page.input_value(f"#{field}")) == value, field
    expect(page.locator("input[name=format][value=hdf5]")).to_be_checked()
    for switch in ("basins", "taper", "offshore", "averaging"):
        expect(page.locator(f"#{switch}")).to_be_checked()
    first = site.previews[0]
    assert (first["extent_x_km"], first["depth_km"], first["format"]) == (
        200,
        30,
        "hdf5",
    )


@pytest.mark.parametrize(
    "purpose, shown, hidden",
    [
        ("general", ["spacing-xy-m", "spacing-z-m", "depth-km", "extent-x"], ["spacing-m", "finest-spacing-m", "depth-m", "vs-floor", "topography"]),
        ("emod3d", ["spacing-m", "topography", "depth-km", "rotation"], ["spacing-xy-m", "spacing-z-m", "finest-spacing-m", "depth-m", "vs-floor"]),
        ("sw4", ["finest-spacing-m", "doubling-1-km", "doubling-2-km", "vs-floor", "depth-km"], ["spacing-m", "spacing-xy-m", "depth-m", "topography"]),
        ("profiles", ["depth-m", "profile-spacing-z-m", "min-vs", "basins"], ["extent-x", "extent-y", "origin-lat", "rotation", "depth-km", "spacing-m", "spacing-xy-m"]),
    ],
)  # fmt: skip
def test_purpose_decides_the_fields(
    page: Page, purpose: str, shown: list[str], hidden: list[str]
):
    choose(page, purpose)
    for field in shown:
        expect(page.locator(f"#{field}")).to_be_visible()
    for field in hidden:
        expect(page.locator(f"#{field}")).to_be_hidden()
    assert page.script_errors == []


def test_each_purpose_starts_with_its_own_values(page: Page):
    choose(page, "sw4")
    assert float(page.input_value("#finest-spacing-m")) == 200
    assert float(page.input_value("#doubling-1-km")) == 3
    assert float(page.input_value("#doubling-2-km")) == 25
    expect(page.locator("#vs-floor")).to_be_checked()
    choose(page, "emod3d")
    assert float(page.input_value("#spacing-m")) == 400
    assert page.input_value("#topography") == "tapered"
    choose(page, "profiles")
    assert float(page.input_value("#depth-m")) == 1000
    assert float(page.input_value("#profile-spacing-z-m")) == 10


@pytest.mark.parametrize("purpose", ["general", "emod3d", "sw4", "profiles"])
def test_request_has_only_the_purposes_keys(
    page: Page, site: StandInSite, purpose: str
):
    if purpose == "profiles":
        upload_sites(page)
    choose(page, purpose)
    expect(page.locator("#generateBtn")).to_be_enabled()
    request = last_preview(site)
    assert request["purpose"] == purpose
    assert set(request) == KEYS[purpose]
    for key, value in request.items():
        if key.endswith(("_km", "_m")) and key != "doubling_depths_km":
            assert isinstance(value, int | float), key
    if purpose == "sw4":
        assert request["doubling_depths_km"] == [3, 25]
        assert request["vs_floor"] is True
    assert (
        request["format"]
        == {
            "general": "hdf5",
            "emod3d": "emod3d",
            "sw4": "sfile",
            "profiles": "csv",
        }[purpose]
    )


def test_grid_size_and_time_come_from_the_server(page: Page):
    expect(page.locator("#grid-dims-display span")).to_have_text("226 x 226 x 51")
    expect(page.locator("#grid-total-display span")).to_have_text("2.6 million")
    expect(page.locator("#grid-modelsize-display span")).to_have_text("104 MB")
    expect(page.locator("#grid-runtime-display span")).to_have_text("15 s")


def test_small_and_large_numbers_are_shown_in_their_units(
    page: Page, site: StandInSite
):
    site.preview = lambda _: (200, PREVIEW | {"points": 3927, "bytes": 1_163_000_000})
    change(page, "depth-km", "31")
    expect(page.locator("#grid-total-display span")).to_have_text("3,927")
    expect(page.locator("#grid-modelsize-display span")).to_have_text("1.16 GB")


def test_two_sw4_grids_are_both_shown(page: Page, site: StandInSite):
    grids = [
        {"name": "fine", "nx": 1001, "ny": 1001, "nz": 27},
        {"name": "medium", "nx": 501, "ny": 501, "nz": 56},
    ]
    site.preview = lambda _: (200, PREVIEW | {"grids": grids})
    choose(page, "sw4")
    dims = page.locator("#grid-dims-display span")
    expect(dims).to_contain_text("1001 x 1001 x 27")
    expect(dims).to_contain_text("501 x 501 x 56")


def test_preview_is_asked_again_after_a_change_but_not_at_every_key(
    page: Page, site: StandInSite
):
    before = len(last_preview(site) and site.previews)
    page.locator("#depth-km").fill("")
    page.locator("#depth-km").press_sequentially("12345", delay=10)
    after = site.previews_after(3 * PREVIEW_DELAY_MS / 1000)
    assert 1 <= len(after) - before <= 2
    assert after[-1]["depth_km"] == 12345


def test_moving_the_box_on_the_map_asks_for_a_new_preview(
    page: Page, site: StandInSite
):
    before = len(last_preview(site) and site.previews)
    # What dragging the rectangle calls.
    page.evaluate("updateFormValues()")
    assert len(site.previews_after(3 * PREVIEW_DELAY_MS / 1000)) == before + 1


def test_refusal_is_shown_beside_its_field_and_the_button_is_off(
    page: Page, site: StandInSite
):
    site.refuse("Depth must be a number from 0.1 to 1000 km.", "depth_km")
    change(page, "depth-km", "5000")
    expect(error_at(page, "depth_km")).to_have_text(
        "Depth must be a number from 0.1 to 1000 km."
    )
    expect(page.locator("#generateBtn")).to_be_disabled()
    expect(page.locator("#downloadBtn")).to_be_disabled()
    expect(page.locator("#grid-total-display span")).to_have_text("---")
    assert page.evaluate("window.lastPreview") is None


def test_refusal_goes_when_the_value_is_corrected(page: Page, site: StandInSite):
    site.refuse("Depth must be a number from 0.1 to 1000 km.", "depth_km")
    change(page, "depth-km", "5000")
    expect(error_at(page, "depth_km")).not_to_be_empty()
    site.preview = site.usual_preview
    change(page, "depth-km", "20")
    expect(error_at(page, "depth_km")).to_be_empty()
    expect(page.locator("#generateBtn")).to_be_enabled()
    expect(page.locator("#grid-total-display span")).to_have_text("2.6 million")


def test_refusal_without_a_field_is_shown_as_the_status(page: Page, site: StandInSite):
    site.refuse("The model would be about 2.57 GB.", None)
    change(page, "depth-km", "45")
    expect(status(page)).to_have_text("The model would be about 2.57 GB.")
    expect(status(page)).to_have_class("status-red")
    site.preview = site.usual_preview
    change(page, "depth-km", "20")
    expect(status(page)).to_be_empty()


def test_server_that_does_not_answer_a_preview_is_reported(
    page: Page, site: StandInSite
):
    site.preview = lambda _: (502, {})
    change(page, "depth-km", "20")
    expect(status(page)).to_contain_text("could not be reached")
    expect(page.locator("#generateBtn")).to_be_disabled()


def test_late_answer_to_an_older_request_is_ignored(page: Page, site: StandInSite):
    def answer(body: dict) -> tuple[int, dict]:
        if body["depth_km"] == 11:
            time.sleep(1.0)
            return 200, PREVIEW | {"points": 1111}
        return 200, PREVIEW | {"points": 2222}

    site.preview = answer
    asked = len(site.previews)
    change(page, "depth-km", "11")
    while len(site.previews) == asked:
        time.sleep(0.02)
    change(page, "depth-km", "22")
    total = page.locator("#grid-total-display span")
    expect(total).to_have_text("2,222")
    page.wait_for_timeout(1300)
    expect(total).to_have_text("2,222")
    assert page.evaluate("window.lastPreview.points") == 2222


def test_footprint_from_the_server_is_drawn(page: Page):
    expect(page.locator("path.model-footprint")).to_have_count(1)
    drawn = page.evaluate(
        "window.modelFootprint.getLatLngs()[0].map(p => [p.lng, p.lat])"
    )
    assert drawn == FOOTPRINT[:-1]


def test_footprint_goes_while_a_request_is_refused(page: Page, site: StandInSite):
    site.refuse(
        "The area lies outside the extent of the tomography model.", "origin_lat"
    )
    change(page, "origin-lat", "-10")
    expect(error_at(page, "origin_lat")).not_to_be_empty()
    expect(page.locator("path.model-footprint")).to_have_count(0)


def test_basins_switch_hides_the_outlines(page: Page, site: StandInSite):
    outlines = page.locator(OUTLINES)
    expect(outlines).to_have_count(1)
    page.uncheck("#basins")
    expect(outlines).to_have_count(0)
    assert last_preview(site)["basins"] is False
    page.check("#basins")
    expect(outlines).to_have_count(1)
    assert page.script_errors == []


def test_outlines_are_drawn_when_they_arrive_before_the_settings(
    page: Page, site: StandInSite
):
    """The switch for the basins is only set once the settings have come."""
    site.settings_delay = 0.7
    page.reload()
    expect(page.locator("#generateBtn")).to_be_enabled()
    expect(page.locator(OUTLINES)).to_have_count(1)


def test_profiles_hide_the_box_and_use_the_uploaded_sites(
    page: Page, site: StandInSite
):
    upload_sites(page)
    choose(page, "profiles")
    expect(page.locator("path.model-rectangle")).to_be_hidden()
    expect(page.locator("path.model-footprint")).to_have_count(0)
    expect(page.locator("#sites-summary")).to_have_text("3 sites")
    assert last_preview(site)["sites"] == [
        {"longitude": 172.63, "latitude": -43.53, "site": "AAA"},
        {"longitude": 174.77, "latitude": -41.28, "site": "B_B"},
        {"longitude": 173.0, "latitude": -42.0, "site": "site_3"},
    ]
    choose(page, "general")
    expect(page.locator("path.model-rectangle")).to_be_visible()


def test_profiles_without_sites_say_what_is_missing(page: Page, site: StandInSite):
    asked = len(last_preview(site) and site.previews)
    choose(page, "profiles")
    expect(error_at(page, "sites")).to_have_text("Upload a file of sites first.")
    expect(page.locator("#generateBtn")).to_be_disabled()
    assert len(site.previews_after(3 * PREVIEW_DELAY_MS / 1000)) == asked
    upload_sites(page)
    expect(error_at(page, "sites")).to_be_empty()
    expect(page.locator("#generateBtn")).to_be_enabled()
    page.click("#clear-locations-btn")
    expect(error_at(page, "sites")).to_have_text("Upload a file of sites first.")


def test_more_sites_than_the_limit_are_refused_by_the_page(
    page: Page, site: StandInSite
):
    """A file of a whole country's stations is larger than a request may be."""
    stations = "".join(
        f"172.{n % 100:02d} -43.{n % 97:02d} S{n}\n" for n in range(2001)
    )
    page.set_input_files(
        "#location-file-input",
        files=[{"name": "s.ll", "mimeType": "text/plain", "buffer": stations.encode()}],
    )
    choose(page, "profiles")
    expect(error_at(page, "sites")).to_have_text(
        "There are 2,001 sites. The most is 2,000."
    )
    expect(page.locator("#generateBtn")).to_be_disabled()
    # The page says so itself: such a request never reaches the server.
    asked = site.previews_after(3 * PREVIEW_DELAY_MS / 1000)
    assert [body for body in asked if body["purpose"] == "profiles"] == []


def test_request_that_is_too_large_is_explained(page: Page, site: StandInSite):
    site.preview = lambda _: (413, {})
    change(page, "depth-km", "20")
    expect(status(page)).to_contain_text("too large")
    assert "could not be reached" not in status(page).inner_text()


def test_emod3d_output_names_its_own_units(page: Page):
    """The engine writes those files in EMOD3D's units, not in m/s."""
    choose(page, "emod3d")
    output = page.locator("#emod3d-output")
    expect(output).to_be_visible()
    expect(output).to_contain_text("km/s")
    expect(output).to_contain_text("g/cm")


def test_generate_button_is_off_while_a_model_is_generated(
    page: Page, site: StandInSite
):
    button = page.locator("#generateBtn")
    site.answers = ["running"]
    generate(page)
    expect(button).to_be_disabled()
    # A change of the form brings a new preview, which must not switch it on.
    change(page, "depth-km", "25")
    expect(page.locator("#downloadBtn")).to_be_enabled()
    expect(button).to_be_disabled()
    page.evaluate("document.getElementById('generateBtn').click()")
    with page.expect_download():
        site.answers = ["done"]
    expect(status(page)).to_have_class("status-green")
    expect(button).to_be_enabled()
    assert len(site.requests) == 1


def test_generate_button_comes_back_after_a_run_that_failed(
    page: Page, site: StandInSite
):
    site.answers = ["running", "failed"]
    generate(page)
    expect(status(page)).to_have_class("status-red")
    expect(page.locator("#generateBtn")).to_be_enabled()


def test_engine_and_data_versions_are_shown(page: Page):
    expect(page.locator("#engine-version")).to_contain_text("2026.12.6")
    expect(page.locator("#engine-version")).to_contain_text("v2026.12.6")


def test_page_does_not_announce_the_change_of_engine(page: Page):
    """Such a note is out of date once the engine before is forgotten."""
    expect(page.locator("#engine-version")).to_contain_text("nzcvm")
    expect(page.locator("#engine-note")).to_have_count(0)
    assert "now generates" not in page.inner_text("#form-container")


def test_units_are_on_the_labels(page: Page):
    assert page.inner_text("label[for=min-vs]") == "Minimum Vs (m/s):"
    assert page.inner_text("label[for=spacing-xy-m]") == "X-Y spacing (m):"
    assert page.inner_text("label[for=depth-km]") == "Depth (km):"


def test_download_gives_the_servers_config(page: Page):
    with page.expect_download() as download:
        page.click("#downloadBtn")
    assert download.value.suggested_filename == "nzcvm.toml"
    with open(download.value.path()) as config:
        assert config.read() == PREVIEW["config"]


def test_copy_gives_the_servers_config(page: Page):
    page.click("#copyBtn")
    expect(page.locator("#copyBtn")).to_have_text("Copied!")
    assert page.evaluate("navigator.clipboard.readText()") == PREVIEW["config"]


def test_long_run_is_downloaded_when_it_is_ready(page: Page, site: StandInSite):
    site.answers = ["queued", "running", "running", "running", "done"]
    with page.expect_download() as download:
        generate(page)
    assert download.value.suggested_filename == "nzcvm_general_x.zip"
    expect(status(page)).to_have_class("status-green")
    assert site.checks == 5
    (request,) = site.requests
    assert request == site.previews[-1]
    assert request["purpose"] == "general"


def test_countdown_is_shown_while_the_model_is_generated(page: Page, site: StandInSite):
    site.answers = ["running"]
    generate(page)
    expect(status(page)).to_contain_text("Estimated time remaining")


def test_failed_status_checks_do_not_end_the_wait(page: Page, site: StandInSite):
    site.answers = ["running", 524, "drop", 502, "running", "drop", "done"]
    with page.expect_download():
        generate(page)
    expect(status(page)).to_have_class("status-green")


def test_page_gives_up_when_no_check_is_answered(page: Page, site: StandInSite):
    site.answers = ["running", 502]
    generate(page)
    expect(status(page)).to_have_class("status-red", timeout=GIVE_UP_MS + 5000)
    expect(status(page)).to_contain_text("lost contact")
    assert site.downloads == 0


def test_slowed_checks_are_not_taken_for_a_lost_connection(
    page: Page, site: StandInSite
):
    """Browsers slow the timers of a hidden tab, to one a minute or so."""
    site.answers = ["running", 502, 502, 502, "running", "done"]
    page.evaluate(
        f"const real = window.setTimeout;"
        f"window.setTimeout = (f, ms) => real(f, ms === {INTERVAL_MS} ? {GIVE_UP_MS} : ms)"
    )
    with page.expect_download():
        generate(page)
    expect(status(page)).to_have_class("status-green")


def test_hours_asleep_do_not_count_as_a_lost_connection(page: Page, site: StandInSite):
    """One check fails as the computer goes to sleep, and some as it wakes."""
    site.answers = ["running", 502, 502, 502, 502, 502, "running", "done"]
    page.evaluate(
        """() => {
            const now = Date.now, fetched = window.fetch;
            let asleep = 0, checks = 0;
            Date.now = () => now() + asleep;
            window.fetch = (address, options) => {
                // The first check after the first failed one comes hours later.
                if (options?.method !== 'POST' && ++checks === 3) asleep = 3 * 3600000;
                return fetched(address, options);
            };
        }"""
    )
    with page.expect_download():
        generate(page)
    expect(status(page)).to_have_class("status-green")


def test_countdown_is_right_after_the_tab_was_hidden(page: Page, site: StandInSite):
    site.answers = ["running"]
    # 55 and a half minutes, so that the minutes do not change during the test.
    site.preview = lambda _: (200, PREVIEW | {"seconds": 3330})
    change(page, "depth-km", "31")
    expect(page.locator("#grid-runtime-display span")).to_have_text("56 min")
    generate(page)
    expect(status(page)).to_contain_text("remaining: 5")
    minutes = int(status(page).inner_text().split("remaining: ")[1].split(":")[0])
    # As if the timers had stood still for half an hour.
    page.evaluate("const now = Date.now; Date.now = () => now() + 30 * 60000")
    expect(status(page)).to_contain_text(f"remaining: {minutes - 30}:")


def test_waiting_for_a_place_is_explained(page: Page, site: StandInSite):
    site.answers = ["queued"]
    generate(page)
    expect(status(page)).to_contain_text("other models")


@pytest.mark.parametrize(
    "answer, message", [("failed", "could not be generated"), (404, "restarted")]
)
def test_run_that_dies_is_explained(
    page: Page, site: StandInSite, answer: str | int, message: str
):
    site.answers = ["running", answer, "running"]
    generate(page)
    expect(status(page)).to_have_class("status-red")
    expect(status(page)).to_contain_text(message)
    checks = site.checks
    page.wait_for_timeout(INTERVAL_MS * 5)
    assert site.checks == checks == 2


def test_generate_sends_the_forms_request_to_runs(page: Page, site: StandInSite):
    upload_sites(page)
    choose(page, "profiles")
    expect(page.locator("#generateBtn")).to_be_enabled()
    with page.expect_download():
        generate(page)
    (request,) = site.requests
    assert request == site.previews[-1]
    assert request["purpose"] == "profiles" and len(request["sites"]) == 3


def test_countdown_starts_from_the_servers_estimate(page: Page, site: StandInSite):
    site.answers = ["running"]
    site.preview = lambda _: (200, PREVIEW | {"seconds": 90})
    change(page, "depth-km", "31")
    expect(page.locator("#grid-runtime-display span")).to_have_text("90 s")
    generate(page)
    expect(status(page)).to_contain_text("remaining: 1:2")


def test_busy_site_is_explained(page: Page, site: StandInSite):
    busy = "The site is busy. Try again in a few minutes."
    site.start = lambda _: (503, {"error": busy})
    generate(page)
    expect(status(page)).to_have_text(busy)
    expect(status(page)).to_have_class("status-red")
    assert site.checks == 0
    # The form can be sent again.
    site.start = lambda _: (202, {"id": RUN_ID})
    with page.expect_download():
        generate(page)
    expect(status(page)).to_have_class("status-green")


def test_refusal_at_the_start_is_shown(page: Page, site: StandInSite):
    sentence = "Depth must be a number from 0.1 to 1000 km."
    site.start = lambda _: (400, {"error": sentence, "field": "depth_km"})
    generate(page)
    expect(error_at(page, "depth_km")).to_have_text(sentence)
    expect(status(page)).to_have_text(sentence)
    expect(status(page)).to_have_class("status-red")
    assert site.checks == 0


def test_refusal_at_the_start_without_a_field_is_shown(page: Page, site: StandInSite):
    sentence = "The model would be about 2.57 GB."
    site.start = lambda _: (400, {"error": sentence, "field": None})
    generate(page)
    expect(status(page)).to_have_text(sentence)


def test_reload_request_is_shown(page: Page, site: StandInSite):
    """A later release may answer this page as this release answers older ones."""
    site.start = lambda _: (410, {"error": "This page is out of date. Reload it."})
    generate(page)
    expect(status(page)).to_have_text("This page is out of date. Reload it.")
    expect(status(page)).to_have_class("status-red")


def test_start_that_is_not_answered_is_explained(page: Page, site: StandInSite):
    site.start = lambda _: (502, {})
    generate(page)
    expect(status(page)).to_contain_text("could not start your model")
    expect(status(page)).to_have_class("status-red")
    assert "{" not in status(page).inner_text()


def test_download_is_named_by_the_server(page: Page):
    with page.expect_download() as download:
        generate(page)
    assert download.value.suggested_filename == "nzcvm_general_x.zip"


def test_success_names_the_new_output_format(page: Page):
    with page.expect_download():
        generate(page)
    link = status(page).locator("a[target=_blank]")
    expect(link).to_have_attribute(
        "href", "https://github.com/ucgmsim/nzcvm#reading-the-output"
    )


def test_locations_can_be_uploaded(page: Page):
    markers = page.locator("path.leaflet-interactive:not([stroke='#ba0045'])")
    before = markers.count()
    upload_sites(page)
    expect(markers).to_have_count(before + 3)
