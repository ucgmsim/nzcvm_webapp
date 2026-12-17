# Release 2: Current Engine, Nine Models and Long Runs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Release the app with `velocity-modelling` 2026.10.2, nine model versions, downloads that `unzip` opens, and models that reach the user however long they take to generate.

**Architecture:** The backend image is rebuilt on slim Debian from a hash-locked list. A model request starts a separate process and returns an ID; the page asks for the run's state and downloads the zip when it is ready. Runs live in `scratch/` on the new drive. The release scripts now replace one release with the next, loading tested images from the bundle.

**Tech Stack:** Python 3.12, Flask, gunicorn, nginx 1.29, plain JavaScript, Bash, Docker Compose v2.35.1 on rootless Docker 28.1, pytest, Playwright with the installed Chrome.

**Spec:** `docs/superpowers/specs/2026-12-17-mantle-move-and-refresh-design.md`, section "Release 2".

## Global Constraints

- No script, test or command touches a path under `/mnt/mantle_data` on Mantle. Andrew runs every sudo command there.
- Release ID `20261219`; previous release `20261218`. Data: `nzcvm_data` at `c547c435d020b6a7ebfbd9cf32f24bc009d6b670` (389 files), installed as `data/nzcvm_data-c547c43`.
- Engine `velocity-modelling==2026.10.2`, with `qcore-utils[cli]` listed beside it. Every Python package is a wheel, pinned with hashes.
- Model list, in this order: `3p01_EP2020 3p01_EP2010 2p09 2p09_no_basin 2p08 2p07 2p06 2p03 2p02`. Shown as "3.01 EP2020", "3.01 EP2010", "2.09", "2.09 no basin", "2.08", "2.07", "2.06", "2.03", "2.02". Selected on load: 2.09.
- 3.01 EP2025 is left out, even if `nzcvm_data` main gains it during this work.
- At most 2 models generated at once; a run is stopped after 7200 s; finished runs are kept 86400 s.
- Run-time estimate: `10 + points * 4.9e-5` seconds. The page's limit stays at 3600 s.
- The "Upload Locations" panel and `papaparse` stay.
- Images are pinned by ID, saved to a tarball, and never pulled on Mantle.
- Test command: `uv run --no-project --with-requirements nzcvm_webapp/nzcvm_webapp_backend/requirements.lock --with pytest --with playwright pytest tests -q`.
- Lint: `uvx ruff check . && uvx ruff format --check .` and `uvx --from shellcheck-py shellcheck -e SC1091 deploy/mantle/*.sh`. Docstrings follow the numpy convention.
- Work on branch `refresh-models`. Commit per task. Nothing is pushed until the release is live and Andrew agrees.

## Review Focus

1. **A model that takes longer than two minutes through Cloudflare.** It is delivered. (Tasks 3 and 4; checked live in Task 9)
2. **One status check fails**, because of a network blip, a sleeping laptop or a 5xx from Cloudflare. The page keeps waiting and still downloads the model. (Task 4)
3. **A run dies**: out of memory, over the time limit, or the service restarts. The page says so within a minute and never waits for ever. (Tasks 3 and 4)
4. **A third model is requested while two are being generated.** It waits, the page says why, and it is generated afterwards. (Tasks 3 and 4)
5. **The installer runs while a model is queued or being generated, with either release live.** It refuses. (Task 5)

## File Structure

| File | Responsibility |
| --- | --- |
| `nzcvm_webapp/nzcvm_webapp_backend/{Dockerfile,startup.sh,requirements-image.in,requirements.lock}`, `.dockerignore` | The backend image |
| `nzcvm_webapp/nzcvm_webapp_backend/model_versions.py` | Names, order and default of the versions; which ones the data supports |
| `nzcvm_webapp/nzcvm_webapp_backend/runs.py` | Start a run, give its state, find its zip, remove old runs |
| `nzcvm_webapp/nzcvm_webapp_backend/run_model.py` | The process behind one run: wait for a place, generate, zip |
| `nzcvm_webapp/nzcvm_webapp_backend/{app,helpers,generate_model_outlines}.py` | Changed to use the above |
| `nzcvm_webapp/nzcvm_webapp_frontend/nginx.conf` | Streams downloads instead of storing them first |
| `index.html`, `js/{apiClient,geojsonHandler,utils}.js` | The page |
| `deploy/mantle/*` | Update installer, rollback to the previous release, image tarball |
| `tests/backend/`, `tests/page/` | New tests |
| `tests/live/{check_page.py,preview_release.sh,rehearse_update.sh}` | Checks on real containers |

`tests/live/rehearse_take_over.sh`, `tests/mantle/test_install.py` and `tests/mantle/test_rollback.py` test the one-off take-over. Tasks 5 and 7 replace them; release 1's own copies of the scripts stay installed on Mantle.

---

### Task 1: The backend image

**Files:**
- Modify: `nzcvm_webapp/nzcvm_webapp_backend/Dockerfile`, `nzcvm_webapp/nzcvm_webapp_backend/startup.sh`, `nzcvm_webapp/nzcvm_webapp_frontend/Dockerfile`, `requirements.txt`
- Create: `.dockerignore`, `nzcvm_webapp/nzcvm_webapp_backend/requirements-image.in`, `nzcvm_webapp/nzcvm_webapp_backend/requirements.lock`

**Interfaces:**
- Produces: image settings `NZCVM_DATA_ROOT=/app/nzcvm_data`, `NZCVM_OUTLINES_DIR=/app/outlines`, working folder `/app`, app package at `/app/nzcvm_webapp`, port 5000.

- [x] **Step 1: Write the requirement lists.** `requirements.txt`: `Flask>=2.0`, `Flask-CORS>=3.0`, `typer>=0.7.0`, `PyYAML>=6.0`, `velocity-modelling==2026.10.2`. `requirements-image.in`: `-r ../../requirements.txt`, `gunicorn>=20.0`, `qcore-utils[cli]`, with a comment on each of the last two saying why it is there (gunicorn is not a dependency of the package; the engine uses the extra without asking for it).

- [x] **Step 2: Lock them**

```bash
uv pip compile --generate-hashes --only-binary :all: --python-version 3.12 \
  --python-platform x86_64-manylinux_2_36 \
  nzcvm_webapp/nzcvm_webapp_backend/requirements-image.in \
  -o nzcvm_webapp/nzcvm_webapp_backend/requirements.lock
```

Expected: exit 0, about 75 packages, among them `docstring-parser`.

- [x] **Step 3: Write the Dockerfile.** `FROM python:3.12-slim-bookworm@sha256:<the digest docker pull reports>`. One stage: nothing is compiled, so a second one would save nothing. Copy the lock and run `pip install --no-cache-dir --require-hashes --only-binary :all: -r`, then copy `nzcvm_webapp/`. `startup.sh` creates `NZCVM_OUTLINES_DIR`, generates the outlines into it (Task 2's `--output`), then `exec`s gunicorn with `--workers 2 --threads 4 --timeout 120`. The threads matter: a plain worker that sends a large file to a slow connection counts as stuck and is killed at the time limit. Frontend: `FROM nginx:1.29-alpine`. `.dockerignore`: everything except `nzcvm_webapp/`, `index.html`, `css/` and `js/`.

- [x] **Step 4: Build and check**

```bash
docker build -t nzcvm-backend:dev -f nzcvm_webapp/nzcvm_webapp_backend/Dockerfile .
docker run --rm nzcvm-backend:dev sh -c 'generate_3d_model --help >/dev/null && timeout --version | head -1 && python -c "import nzcvm_webapp.nzcvm_webapp_backend.app"'
```

Expected: a `timeout (GNU coreutils)` line and exit 0.

- [x] **Step 5: Commit** — `git commit -m "Build the backend on slim Debian with locked packages"`

---

### Task 2: The model list and outlines

**Files:**
- Create: `nzcvm_webapp/nzcvm_webapp_backend/model_versions.py`, `tests/backend/test_model_versions.py`
- Modify: `nzcvm_webapp/nzcvm_webapp_backend/app.py` (lines 26-32 and `list_model_versions`), `nzcvm_webapp/nzcvm_webapp_backend/generate_model_outlines.py` (`process_model_version`, `main`, the two commands)

**Interfaces:**
- Produces in `model_versions.py`: `DEFAULT_VERSION = "2p09"`; `display_name(version: str) -> str`; `in_list_order(versions: Iterable[str]) -> list[str]`; `missing_tomography(definition: dict, registry: dict) -> list[str]`.
- Produces: `app.MODEL_VERSIONS_DIR`, from `velocity_modelling.constants.MODEL_VERSIONS_ROOT`; `app.GEOJSON_DIR`, from `NZCVM_OUTLINES_DIR`, default `/app/outlines`.
- Produces: each entry of `model-versions/list` gains `"default": bool`; its other keys are unchanged.
- Produces: generator option `--output DIR`, required; `--path` now defaults to the installed package.

- [x] **Step 1: Write the failing tests**

```python
NINE = ["3p01_EP2020", "3p01_EP2010", "2p09", "2p09_no_basin", "2p08", "2p07", "2p06", "2p03", "2p02"]

def test_versions_are_listed_newest_first():
    assert in_list_order(sorted(NINE)) == NINE
@pytest.mark.parametrize("version, name", [
    ("2p09", "2.09"), ("3p01_EP2020", "3.01 EP2020"), ("2p09_no_basin", "2.09 no basin")])
def test_display_name_keeps_capitals(version, name): ...
def test_list_names_one_default(client):               # Flask test client, folders in tmp_path
    assert [m["version"] for m in models if m["default"]] == ["2p09"]
def test_version_whose_tomography_the_data_lacks_is_left_out(generate, capsys):   # registry without EP2025
    assert not (outlines / "3p01_EP2025_basins.geojson").exists()
    assert "3p01_EP2025" in out and "EP2025" in out and "2p09_basins.geojson" exists
def test_version_without_basins_has_empty_outlines(generate):
    assert json.loads(no_basin_file) == {"type": "FeatureCollection", "features": []}
def test_version_whose_basins_have_no_outline_files_is_left_out(generate): ...as today, with the reason printed
def test_installed_engine_has_exactly_these_versions():
    assert {p.stem for p in MODEL_VERSIONS_ROOT.glob("*.yaml")} == {*NINE, "3p01_EP2025"}
```

- [x] **Step 2: Run them; expect failures** because `model_versions` does not exist.

- [x] **Step 3: Implement.** Order: higher version first; within a version, the plain one first, then the descriptors in reverse alphabetical order. `missing_tomography` compares the definition's `tomography` names with the registry's; `main` reads `NZCVM_DATA_ROOT/nzcvm_registry.yaml` once. The list endpoint keeps listing a version only if its outline file exists, so leaving out the file leaves out the version.

- [x] **Step 4: Run the tests and lint; expect all to pass**

- [x] **Step 5: Commit** — `git commit -m "List every model version that the data supports"`

---

### Task 3: Runs that outlast the request

**Files:**
- Create: `nzcvm_webapp/nzcvm_webapp_backend/runs.py`, `nzcvm_webapp/nzcvm_webapp_backend/run_model.py`, `tests/backend/test_runs.py`
- Modify: `nzcvm_webapp/nzcvm_webapp_backend/app.py` (`handle_run_nzcvm`), `nzcvm_webapp/nzcvm_webapp_backend/helpers.py` (Deflate; `run_nzcvm_process` removed), `nzcvm_webapp/nzcvm_webapp_frontend/nginx.conf` (`proxy_buffering off` for `/run-nzcvm`)

**Interfaces:**
- Produces in `runs.py`: `start(config: dict) -> str`, `state(run_id: str) -> str | None`, `zip_path(run_id: str) -> Path`, `remove_old() -> None`. States: `"queued"`, `"running"`, `"done"`, `"failed"`; `None` for an unknown run.
- Produces: settings from the environment, with defaults: `NZCVM_SCRATCH_DIR` (`/tmp/nzcvm_runs`), `NZCVM_MAX_RUNS` (2), `NZCVM_RUN_LIMIT_SECONDS` (7200), `NZCVM_KEEP_SECONDS` (86400).
- Produces: `POST run-nzcvm` → 202 `{"id": ID}`, or 400 as now; `GET run-nzcvm/<uuid:run_id>` → `{"state": STATE}` or 404; `GET run-nzcvm/<uuid:run_id>/download` → the zip named `nzcvm_output_<UTC start time>.zip`, or 404 if it is not ready. The two GETs send `Cache-Control: no-store`.
- Produces: a run's folder `<scratch>/<id>/` holds `nzcvm.cfg`, `lock`, `started`, `nzcvm_output/` (from the request until the run ends, whichever way), and then `nzcvm_output.zip` or `failed`. Task 5's installer check relies on `nzcvm_output` at that depth.

How a run's state is known without a database, since the two gunicorn workers share nothing but the folder:

```python
# runs.start: the child inherits a lock that only its death can release.
fd = os.open(folder / "lock", os.O_CREAT | os.O_RDWR)
fcntl.flock(fd, fcntl.LOCK_EX)
subprocess.Popen([sys.executable, "-m", "nzcvm_webapp.nzcvm_webapp_backend.run_model", str(folder)],
                 pass_fds=[fd], start_new_session=True)
os.close(fd)
# runs.state: zip there -> done; "failed" there -> failed; lock free -> look once more, then failed;
# "started" there -> running; otherwise queued.
```

`run_model.py` waits for one of `NZCVM_MAX_RUNS` lock files `<scratch>/place-<n>`, trying each every second; touches `started`; runs `timeout --kill-after=10 <limit> generate_3d_model <folder>/nzcvm.cfg --out-dir <folder>/nzcvm_output --output-format HDF5 --np 2`; copies `nzcvm.cfg` into the output; zips to `nzcvm_output.zip.partial`; renames it; removes `nzcvm_output`. Any failure writes the reason to `failed` and removes `nzcvm_output`. (Tried on 17 December 2026: the time limit leaves no engine process behind, and the command's model is bit-identical to the app's.)

- [x] **Step 1: Write the failing tests.** A stand-in `generate_3d_model` at the front of PATH writes an output file, or sleeps, fails or kills its parent, as a key in the config says. Everything else is real: processes, locks and Flask's test client.

```python
def test_request_returns_at_once_and_the_model_follows(client):
    assert response.status_code == 202 and elapsed < 2
    assert wait_for(client, run_id) == "done"
    assert names_in(zip) == {"velocity_model.h5", "nzcvm.cfg"}
def test_zip_uses_deflate(client): ...every entry has compress_type ZIP_DEFLATED
def test_third_run_waits_for_a_place(client):          # two sleeping runs
    assert state(third) == "queued"                    # then, after one ends:
    assert wait_for(client, third) == "done"
@pytest.mark.parametrize("ending", ["engine_fails", "over_the_limit", "run_process_killed", "no_output"])
def test_run_that_dies_is_reported(client, ending):
    assert wait_for(client, run_id, timeout=15) == "failed"
def test_dead_run_gives_its_place_back(client): ...a run after a killed one still finishes, with NZCVM_MAX_RUNS=1
def test_other_requests_are_answered_during_a_run(client): ...model-versions/list in under 1 s
def test_unknown_run_is_404(client): ...for a random uuid, and for "../../etc"
def test_download_is_404_until_the_run_is_done(client): ...
def test_old_finished_runs_are_removed(client):        # NZCVM_KEEP_SECONDS=1; a new request clears them
    assert not old.exists() and running.exists()
def test_output_folder_exists_only_while_a_run_is_unfinished(client): ...queued, running, done, failed
def test_missing_field_is_refused(client): ...400 naming the field, and no folder is made
```

- [x] **Step 2: Run them; expect failures** because `runs` does not exist.

- [x] **Step 3: Implement.** `remove_old` runs at each request and removes finished or failed runs older than the limit, judged by the folder's `lock` being free. The engine's output goes to the container's log, as now.

- [x] **Step 4: Run the tests and lint; expect all to pass**

- [x] **Step 5: Commit** — `git commit -m "Generate models in the background so that long runs arrive"`

---

### Task 4: The page

**Files:**
- Modify: `js/apiClient.js` (`generateModelAndDownload`), `js/geojsonHandler.js` (`populateModelVersionDropdown`), `js/utils.js` (`calculateApproxRunTime`), `index.html` (lines 18-19 imports, line 78 label)
- Test: `tests/page/conftest.py`, `tests/page/test_page.py`

**Interfaces:**
- Consumes: the list's `default` key (Task 2) and the three `run-nzcvm` addresses (Task 3).
- Produces: fixture `page`, the real page opened in Chrome (`channel="chrome"`) from a small stand-in server whose answers a test can set; used again by `check_page.py` in Task 6.

- [x] **Step 1: Write the failing tests**

```python
def test_default_version_is_selected_though_it_is_not_first(page):
    assert options[0] == "3.01 EP2020" and selected == "2.09"
def test_min_vs_is_labelled_in_km_per_second(page): ..."Min Vs (km/s):"
def test_long_run_is_downloaded_when_it_is_ready(page):     # running, running, done
    assert download.suggested_filename.endswith(".zip") and "status-green" in status.classes
def test_failed_status_checks_do_not_end_the_wait(page):    # running, 524, dropped connection, done
    assert download happened
def test_page_gives_up_after_a_minute_without_any_answer(page): ...says the connection was lost, in red
def test_waiting_for_a_place_is_explained(page):            # queued
    assert "other models" in status.text
@pytest.mark.parametrize("answer, message", [("failed", "could not be generated"), (404, "restarted")])
def test_run_that_dies_is_explained(page, answer, message): ...in red, and no further checks are sent
def test_default_grid_is_accepted(page): ...the request is sent
def test_model_estimated_at_an_hour_is_refused(page): ...no request is sent
def test_locations_can_be_uploaded(page): ...two markers more after a .ll file with two lines
def test_version_without_basins_draws_no_outlines(page): ...and raises no error
def test_page_loads_without_script_errors(page): ...
```

- [x] **Step 2: Run them; expect failures** (the default, label, long-run and grid tests; the upload and refusal tests should pass already, as they describe what must not change).

- [x] **Step 3: Implement.** Check every 5 s (the tests set `window.NZCVM_CHECK_INTERVAL_MS`), starting with the first answer to the request. Only an answer of `failed` or 404 ends the wait, or 60 s without any usable answer. The countdown starts when the state becomes `running`. The download is a plain link to `run-nzcvm/<id>/download`, so the browser streams it and need not hold it in memory. Imports: `https://esm.sh/leaflet@1.9.4` and `https://esm.sh/leaflet-auto-graticule@2.0.0?deps=leaflet@1.9.4`.

- [x] **Step 4: Run the tests; expect all to pass**

- [x] **Step 5: Commit** — `git commit -m "Make the page wait for long models and start with 2.09"`

---

### Task 5: Release scripts for an update

**Files:**
- Modify: `deploy/mantle/{compose.yml,container-service.sh,install-public.sh,rollback-public.sh,make-bundle.sh}`, `tests/mantle/{conftest.py,fake_mantle.py,test_container_service.py,test_bundle.py}`
- Replace: `tests/mantle/test_install.py`, `tests/mantle/test_rollback.py`
- Create: `deploy/mantle/releases/20261219/{nzcvm_webapp.service,data.sha256}` (its `deployment.env` comes in Task 6, when the images exist)

**Interfaces:**
- Consumes: the run folders of Task 3.
- Produces: `compose.yml` mounts `${NZCVM_WEBAPP_SCRATCH_DIR:?}` at `/scratch`, read-write, with `create_host_path: false`, and sets `NZCVM_SCRATCH_DIR: /scratch`.
- Produces: `deployment.env` gains `NZCVM_WEBAPP_PREVIOUS_RELEASE_ID`. The previous image IDs are read from that release's own `deployment.env`.
- Produces: `make-bundle.sh RELEASE_ID DEST` adds `images.tar.gz`, from `docker save` of the two pinned IDs, and refuses if either is missing from the local Docker.
- Produces: `install-public.sh [--check]` and `rollback-public.sh`, as release 1's but between two releases. The installer keeps `images.tar.gz` in the release folder, so the images can be loaded again.

- [x] **Step 1: Write the failing tests.** The fake server starts with release 20261218 live and the two `-pre-move` containers stopped. Keep every test of release 1 that still has a meaning, adapted: `--check` changes nothing; refusals for a damaged bundle, wrong or extra data, an unmounted drive, the wrong host or user; a failed, interrupted or disconnected switch returns to the previous release; a failed return is the last thing said; a second install reports "already installed"; scripts work from a folder the service's account cannot enter. New:

```python
def test_install_replaces_the_previous_release(mantle):
    assert both containers run the new images and mantle.unit.read_text() == NEW_UNIT
    assert pre_move containers are unchanged
def test_images_are_loaded_only_when_absent(mantle): ...one `docker image load`; none when both IDs are there
def test_image_with_another_id_is_refused(mantle): ...before the old release stops
@pytest.mark.parametrize("fault, message", [
    ("previous_release_not_running", "20261218"), ("another_unit_installed", "nzcvm_webapp.service"),
    ("system_disk_nearly_full", "3 GiB"),          # only when images must be loaded
    ("run_unfinished_in_release_1", "A model is being generated"),     # /tmp
    ("run_unfinished_in_release_2", "A model is being generated")])    # /scratch
def test_refusal_leaves_the_previous_release_running(mantle, fault, message): ...
def test_scratch_belongs_to_the_service_and_is_emptied_at_start(mantle):
    assert scratch mode == 0o700 and "install -o nzcvm_webapp" was used and it is empty after prepare
def test_trial_does_not_empty_scratch(mantle): ...the live release's runs are still there
def test_rollback_returns_to_the_previous_release(mantle): ...and works from every partial state
```

- [x] **Step 2: Run them; expect failures**

- [x] **Step 3: Implement.** Changes from release 1's scripts:
  - `prepare` empties `scratch/` after `compose down`; `trial` never does. `container-service.sh` sets `NZCVM_WEBAPP_SCRATCH_DIR`.
  - The installer requires the installed unit to equal `releases/20261218/nzcvm_webapp.service`, that service active, and both containers on that release's images. It needs 3 GiB free on `/home` if images must be loaded.
  - The check for a running model: `docker exec nzcvm_webapp_backend sh -c 'find "${NZCVM_SCRATCH_DIR:-/tmp}" -mindepth 2 -maxdepth 2 -name nzcvm_output -mmin -130'`. A failure to ask is a refusal, as now.
  - The switch: `systemctl stop`, replace the unit in one step, `daemon-reload`, `reset-failed`, `start`, then the same last checks as release 1.
  - The rollback: `daemon-reload`, `stop`, the previous release's unit, `daemon-reload`, `reset-failed`, `start`, then active, healthy on that release's images, and answering on port 8888.

- [x] **Step 4: Make the data manifest** from a fresh copy, as in release 1. Expected: 389 lines, matching the copy fetched on 17 December 2026.

- [x] **Step 5: Run the tests and lint; expect all to pass.** Then break each new check once, by hand, and confirm that a test fails.

- [x] **Step 6: Commit** — `git commit -m "Make the release scripts replace one release with the next"`

---

### Task 6: Preview and pin

**Files:**
- Create: `tests/live/check_page.py`, `tests/live/preview_release.sh`, `deploy/mantle/releases/20261219/deployment.env`
- Modify: `tests/live/check_site.py` (`model` follows both kinds of answer and takes `--version`), `tests/test_check_site.py`

**Interfaces:**
- Produces: `check_site.py model URL DIR [--version V]`; `check_page.py URL` (opens the real page, checks the list, default, label, outlines and upload panel, generates a small model with the button, and runs `unzip -t` on the download); `preview_release.sh RELEASE_ID DATA_DIR`, printing `PASS` last.

- [x] **Step 1: Write the failing tests** for `check_site.py` against the stand-in server: a 202 answer is followed to its zip; a `failed` run exits 1; the old kind of answer still works.

- [x] **Step 2: Implement `check_site.py` and `check_page.py`; run the tests**

- [x] **Step 3: Write `preview_release.sh`.** It starts the images named in the release's `deployment.env` as project `nzcvm_webapp_preview` on `127.0.0.1:18889`, with the data read-only, and checks:
  1. `check_site.py save` works, and the list equals `NZCVM_WEBAPP_MODEL_VERSIONS`.
  2. Every outline file but `2p09_no_basin`'s has features. The log leaves out `3p01_EP2025` with its reason, and has no "Could not find GeoJSON" line.
  3. A small model for each of the nine versions has the shape 25 x 50 x 50 and no NaN.
  4. The 2.09 model equals what the engine makes outside the image: `uv run --with velocity-modelling==2026.10.2 --with 'qcore-utils[cli]' generate_3d_model`, same config and data.
  5. 3.01 EP2020 is bit-identical to 2.09, as their definitions are the same.
  6. `check_page.py` passes.
  7. Three runs at once: two run, one is queued, all three arrive.
  8. A 16 MB download held to 100 KB/s, which takes longer than gunicorn's 120 s limit, arrives whole, and nginx writes no temporary file for it.

- [x] **Step 4: Build both images, write their IDs into `deployment.env`, and run the preview**

```bash
tests/live/preview_release.sh 20261219 "$SCRATCH/nzcvm_data-c547c43"
```

Expected last line: `PASS`. If a version cannot be produced, stop and tell Andrew. If the app code changes after this, build, pin and preview again.

- [x] **Step 5: Time it.** Generate 2.5 million points (90 x 90 x 20 km at 0.4 km) with 2.09 in the new images. Expected: within 10 % of the 110 s measured on 17 December 2026; otherwise scale 4.9e-5 and repeat steps 4 and 5.

- [x] **Step 6: Commit** — `git commit -m "Pin release 20261219 and add its preview"`

---

### Task 7: Rehearse the update

**Files:**
- Create: `tests/live/rehearse_update.sh`; delete `tests/live/rehearse_take_over.sh`

- [x] **Step 1: Write it**, reusing the take-over rehearsal's stand-ins. Release 1 runs first, installed from `git show` of its scripts at the commit that was installed, with its real images. The two new images are removed from the workstation's Docker after the bundle is made, so that loading them is real. Then:
  1. `--check`, then install; the site lists the nine versions; a small model is delivered; the mounts are exactly the new data (read-only) and `scratch`.
  2. A second install reports "already installed".
  3. `docker kill` of the backend during a run: the service recovers and the run is reported as gone.
  4. Rollback, from a closed folder: the site equals the copy saved from release 1.
  5. Install during a run on release 1, and again with an unfinished run on release 2's scripts: refused, and the run completes.
  6. A new service that does not start, and a connection lost during the stop: release 1 is back.

- [x] **Step 2: Run it with Compose v5.5.0 and v2.35.1.** Expected last line: `PASS`, and no container, network or folder left behind. Put each fault found into the unit tests as well.

- [x] **Step 3: Commit** — `git commit -m "Rehearse the update on real Docker"`

---

### Task 8: Lint and documentation

- [x] **Step 1:** Fix the 18 ruff findings in the existing backend files, changing no behaviour, so that CI's ruff check passes. Expected: `uvx ruff check .` reports nothing.
- [x] **Step 2:** Update `deploy/mantle/README.md`: building and previewing images, the update procedure, `scratch/`, rolling back to release 20261218, and that a restart of the service ends runs. Update the API and development parts of `readme.md`.
- [x] **Step 3:** Run CI's dependency check in a copy without `pyproject.toml`: no new findings.
- [x] **Step 4: Commit** — `git commit -m "Fix lint findings and document release 2"`

Then one independent review of the whole branch, before Task 9.

---

### Task 9: The release

Stop at the first result that differs from what is expected.

- [x] **Step 1 (Andrew, Mantle): make room.** Loading the images needs about 2.6 GB for a moment, on a disk with 4.3 GB free. List the app's images first and send the list:

```bash
sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock image ls --all
```

The implementer names the unused ones to remove, with the exact command. The images of release 1 stay: they are the way back.

- [x] **Step 2 (implementer):** save the live site; stage the bundle; fetch the data on Mantle; verify both against their checksums.
- [x] **Step 3 (Andrew):** `install-public.sh --check`. Expected: "Every check passed. Nothing was changed."
- [x] **Step 4 (Andrew):** at a quiet moment, `install-public.sh`. Expected: ends with the rollback command.
- [x] **Step 5 (implementer):** through the public address: the nine versions; a small model equal to the preview's; **a 2.5 million point model, which fails today, is delivered**; `check_page.py` passes. On Mantle: no mount of the old drive, `scratch` on `tank`, the RAID error count still 1023. Compare that model's time with the page's estimate and report the difference.
- [x] **Step 6 (Andrew, browser):** generate a model that takes several minutes, with the page's own button.
- [x] **Step 7 (implementer):** update the design's status and the project notes. Ask Andrew about pushing the branch and opening a pull request, and about a later clean-up of the `-pre-move` containers.

If anything is wrong after step 4, Andrew runs:

```bash
sudo bash /mnt/new_data/web_apps/nzcvm_webapp/releases/20261219/rollback-public.sh
```
