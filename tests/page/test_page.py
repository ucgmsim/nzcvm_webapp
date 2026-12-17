"""Use the real page in Chrome, with stand-in answers for the backend.

The page loads its map library from the internet, as it does for its users.
"""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright
from stand_in_site import StandInSite

# The page checks on a run this often here; every few seconds for its users.
INTERVAL_MS = 50
GIVE_UP_MS = 1500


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
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    opened = context.new_page()
    opened.script_errors = []
    opened.on("pageerror", lambda error: opened.script_errors.append(str(error)))
    opened.add_init_script(
        f"window.NZCVM_CHECK_INTERVAL_MS = {INTERVAL_MS};"
        f"window.NZCVM_GIVE_UP_MS = {GIVE_UP_MS};"
    )
    opened.goto(site.url)
    expect(opened.locator("path.leaflet-interactive").first).to_be_visible()
    yield opened
    context.close()


def generate(page: Page) -> None:
    page.click("#generateBtn")


def set_small_grid(page: Page) -> None:
    for field, value in (("extent-x", "20"), ("extent-y", "20"), ("extent-zmax", "10")):
        page.fill(f"#{field}", value)
        page.dispatch_event(f"#{field}", "change")


def status(page: Page):
    return page.locator("#status-message")


def test_page_loads_without_script_errors(page: Page):
    assert page.script_errors == []


def test_default_version_is_selected_though_it_is_not_first(page: Page):
    options = page.locator("#model-version option")
    assert options.all_text_contents() == ["3.01 EP2020", "2.09", "2.09 no basin"]
    selected = page.eval_on_selector(
        "#model-version", "list => list.selectedOptions[0].textContent"
    )
    assert selected == "2.09"


def test_min_vs_is_labelled_in_km_per_second(page: Page):
    """The value goes to the engine as it is, and 0.5 means km/s there."""
    assert page.inner_text("label[for=min-vs]") == "Min Vs (km/s):"


def test_version_without_basins_draws_no_outlines(page: Page):
    outlines = page.locator("path.leaflet-interactive[stroke='#ba0045']")
    expect(outlines).to_have_count(1)
    page.select_option("#model-version", label="2.09 no basin")
    expect(outlines).to_have_count(0)
    page.select_option("#model-version", label="3.01 EP2020")
    expect(outlines).to_have_count(1)
    assert page.script_errors == []


def test_long_run_is_downloaded_when_it_is_ready(page: Page, site: StandInSite):
    site.answers = ["queued", "running", "running", "running", "done"]
    page.select_option("#model-version", label="3.01 EP2020")
    set_small_grid(page)
    with page.expect_download() as download:
        generate(page)
    assert download.value.suggested_filename == "nzcvm_output_x.zip"
    expect(status(page)).to_have_class("status-green")
    assert site.checks == 5
    (request,) = site.requests
    assert request["MODEL_VERSION"] == "3.01_EP2020"
    assert request["EXTENT_X"] == 20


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


def test_default_grid_is_accepted(page: Page, site: StandInSite):
    site.answers = ["running"]
    generate(page)
    expect(status(page)).to_contain_text("remaining: 5")  # 50-odd minutes
    assert site.requests[0]["EXTENT_X"] == 300


def test_grid_has_the_depth_level_that_the_engine_adds(page: Page):
    """20 km at 0.4 km is 50 columns; 10 km deep is 25 levels, and one more."""
    set_small_grid(page)
    expect(page.locator("#grid-nx-display span")).to_have_text("50")
    expect(page.locator("#grid-nz-display span")).to_have_text("26")
    expect(page.locator("#grid-total-display span")).to_have_text("65,000")


def test_model_estimated_at_an_hour_is_refused(page: Page, site: StandInSite):
    page.fill("#xy-spacing", "0.3")
    generate(page)
    expect(status(page)).to_contain_text("less than 1 hour")
    assert site.requests == []


def test_locations_can_be_uploaded(page: Page):
    markers = page.locator("path.leaflet-interactive:not([stroke='#ba0045'])")
    before = markers.count()
    stations = b"172.63 -43.53 AAA\n174.77 -41.28 BBB\n"
    page.set_input_files(
        "#location-file-input",
        files=[{"name": "s.ll", "mimeType": "text/plain", "buffer": stations}],
    )
    expect(markers).to_have_count(before + 2)
