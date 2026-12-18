# Release 3: the `nzcvm` Engine and a Form by Purpose — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The web app generates every model with Jake's `nzcvm` engine, from a form that starts with the model's purpose, and is installed on Mantle as release 20261220.

**Architecture:** The page sends a purpose and numbers. The backend checks them, builds the engine's config as plain data from a copy of the team's standard settings, lets the engine's own classes validate it, and answers the page's questions about grid, size and footprint from the engine. A run is `nzcvm generate` in the background, with release 2's run folders. The release scripts keep their logic and take the site's check address and the data's marker file from each release's `deployment.env`.

**Tech Stack:** Python 3.13, Flask, gunicorn, `nzcvm` (PyPI), PyYAML, `tomli_w`, shapely and pyproj (both come with `nzcvm`); plain JavaScript with Leaflet; nginx; Docker Compose under rootless Docker; bash; pytest, Playwright with the installed Chrome.

**Spec:** `docs/superpowers/specs/2026-12-18-nzcvm-engine-design.md`

## Global Constraints

- Never read or write `/mnt/mantle_data` on Mantle. Every `sudo` command on Mantle is run by Andrew.
- The branch `nzcvm-engine` is not pushed until the release is live. Commits and documents describe what this release does, not what the live site lacks.
- Commit messages end with the two trailer lines in `/tmp/claude-1000/s/586883840051/scratchpad/trailer.txt`.
- Engine: `nzcvm` at the newest release on the day of Task 1 (`v2026.12.5` on 18 December 2026), with `zfpy!=1.0.1.post0`. Python 3.13. Wheels only, hash-locked. The data is `models-<tag>.zip` and `resources-<tag>.zip` of the same tag.
- The engine's `to_toml()` writes empty grids and layers. A config is a `dict`; `VelocityModelConfig.from_dict(d)` validates it and `tomli_w.dumps(d)` writes it.
- No path, glob or layer type in a config comes from a request. In the container every path starts with `/nzcvm`.
- Limits: model size 2,000,000,000 bytes before zipping; 2,000 sites; 2 runs at once; 10 waiting; 8 threads a run; 1,800 s a run; finished models kept 7,200 s; `scratch/` 50,000,000,000 bytes; outlines file under 1,000,000 bytes.
- Messages, word for word: `This page is out of date. Reload it.` (410) and `The site is busy. Try again in a few minutes.` (503).
- The backend's new addresses are all under `api/`, because nginx sends requests to the backend by their first path segment. The design's table names them without the prefix; it is corrected in the same commit as this plan.
- A refused request is status 400 with `{"error": <one sentence>, "field": <request key or null>}`. No request leads to status 500.
- The run folder keeps `lock`, `started`, `nzcvm_output/`, `nzcvm_output.zip` and `failed`, with their meaning: the installer of this and of the live release reads them.
- Units on the form and in requests: km for extents and model depth, m for spacings and profile depth, m/s for Vs.
- `ruff check .`, `ruff format --check` on Python files, and `shellcheck -e SC1091` on every `*.sh` stay clean.
- Tests run with `uv run -q --no-project --python 3.13 --with-requirements nzcvm_webapp/nzcvm_webapp_backend/requirements.lock --with pytest --with pytest-xdist --with playwright pytest`. Below, `PYTEST` stands for that.

## Review Focus

1. **A value of the wrong kind**: a string, `true`, `null`, a list, `NaN`, `Infinity` or `1e400` where a number belongs, or a request that is not an object. Expected: 400 with the field's name, never 500. (Task 3)
2. **A box at the edge**: a rotated box whose corner alone leaves the tomography's extent, and a site exactly outside it. Expected: refused, with a message that names the extent. (Task 4)
3. **Two requests at the same moment when one more would pass a limit** (ten waiting, or `scratch/` full). Expected: one is accepted and one gets 503. (Task 6)
4. **A model that turns out larger than its estimate.** Expected: the run fails with a reason, and its files are removed; `scratch/` does not pass its limit by more than one model. (Task 6)
5. **A page from release 2 that is still open** when this release goes live. Expected: its request gets 410 and the page shows the sentence. (Tasks 7 and 11)

## File Structure

| File | Responsibility |
| --- | --- |
| `requirements.txt`, `nzcvm_webapp/nzcvm_webapp_backend/{requirements-image.in,requirements.lock,Dockerfile,startup.sh}` | The backend's packages and image |
| `nzcvm_webapp/nzcvm_webapp_backend/standard_settings.yaml` | The team's standard settings, copied from `ucgmsim/workflow` |
| `nzcvm_webapp/nzcvm_webapp_backend/settings.py` | Limits, start values, data folder, versions; the answer of `GET settings` |
| `nzcvm_webapp/nzcvm_webapp_backend/model_request.py` | A request: checked, and turned into the engine's config |
| `nzcvm_webapp/nzcvm_webapp_backend/preview.py` | What a request's model will be: grids, points, size, time, footprint, config text |
| `nzcvm_webapp/nzcvm_webapp_backend/outlines.py` | The basins' outlines as GeoJSON |
| `nzcvm_webapp/nzcvm_webapp_backend/{runs,run_model,helpers,app}.py` | Changed: runs of the new engine, and the addresses |
| `tools/compare_standard.py` | Shows how the standard settings differ from a commit of `workflow` |
| `index.html`, `css/styles.css`, `js/{formHandler,apiClient,geojsonHandler,locationUpload,utils}.js` | The page |
| `deploy/mantle/{compose.yml,container-service.sh,install-public.sh,rollback-public.sh,fetch-data.sh,make-bundle.sh,README.md}`, `deploy/mantle/releases/20261220/` | The release |
| `tests/synthetic_data.sh`, `tests/backend/`, `tests/page/`, `tests/mantle/`, `tests/live/` | Tests |

Deleted: `model_versions.py`, `generate_model_outlines.py`, `tests/backend/test_model_versions.py`, `nzcvm_webapp.service` at the top of the repo.

---

### Task 1: The engine's packages, and data to test with

**Files:**
- Modify: `requirements.txt`, `nzcvm_webapp/nzcvm_webapp_backend/requirements-image.in`, `nzcvm_webapp/nzcvm_webapp_backend/requirements.lock`, `pyproject.toml`, `nzcvm_webapp/nzcvm_webapp_backend/app.py`
- Create: `tests/synthetic_data.sh`, `tests/backend/conftest.py`, `tests/backend/test_engine.py`
- Delete: `nzcvm_webapp/nzcvm_webapp_backend/model_versions.py`, `nzcvm_webapp/nzcvm_webapp_backend/generate_model_outlines.py`, `tests/backend/test_model_versions.py`

**Interfaces:**
- Produces: fixture `data_root` (session scope) in `tests/backend/conftest.py`: a folder with `models/ep2020.zarr`, `models/gully.zarr`, `models/terrace.zarr`, `resources/dem.zarr`, `resources/vs30.zarr`, `resources/coastline.wkb.gz`. It sets nothing in the environment.
- Produces: `tests/synthetic_data.sh DEST`, which builds that folder with the installed `nzcvm` in about 20 s.

- [ ] **Step 1: Write the requirement lists.** `requirements.txt`: `Flask>=2.0`, `PyYAML>=6.0`, `tomli-w>=1.0`, `nzcvm==<newest>`. `requirements-image.in`: `-r ../../requirements.txt`, `gunicorn>=20.0`, `zfpy!=1.0.1.post0`, with a comment that says why (numcodecs cannot parse that version). `velocity-modelling`, `qcore-utils`, `Flask-CORS` and `typer` go. `pyproject.toml`: `requires-python = ">=3.13"`.

- [ ] **Step 2: Lock them**

```bash
uv pip compile --generate-hashes --only-binary :all: --python-version 3.13 \
  --python-platform x86_64-manylinux_2_36 \
  nzcvm_webapp/nzcvm_webapp_backend/requirements-image.in \
  -o nzcvm_webapp/nzcvm_webapp_backend/requirements.lock
```

Expected: exit 0; the lock names `nzcvm` and `zfpy==1.0.1`, and not `velocity-modelling`.

- [ ] **Step 3: Write `tests/synthetic_data.sh`.** The commands of the engine's `just synthetic`, run with `nzcvm` from `PATH`, writing the DEM, Vs30 and coastline into `DEST/resources`, the tomography as `DEST/models/ep2020.zarr`, and the basins `gully` and `terrace` into `DEST/models`. The working command list is in `/tmp/claude-1000/s/586883840051/scratchpad/synth/build.sh`; only the destinations differ.

- [ ] **Step 4: Write the failing test** in `tests/backend/test_engine.py`

```python
def test_engine_generates_a_model_from_the_test_data(data_root, tmp_path):
    # the grid and layers of the engine's examples/synthetic.toml, paths under data_root
    subprocess.run(["nzcvm", "generate", config, tmp_path / "model.h5"], check=True)
    with h5py.File(tmp_path / "model.h5") as model:
        assert model["qualities/grid/vs"].shape == (41, 37, 11)
```

- [ ] **Step 5: Run it.** `PYTEST tests/backend/test_engine.py -q`. Expected: FAIL, fixture `data_root` not found.

- [ ] **Step 6: Write the fixture.** It runs `tests/synthetic_data.sh` once a session into `tmp_path_factory`.

- [ ] **Step 7: Remove what only the old engine needs.** Delete the three files. In `app.py`, remove the routes `model-versions/list`, `geojson/list` and `geojson/<filename>`, their imports and constants, and `CORS`.

- [ ] **Step 8: Run the suite.** `PYTEST -q -n 8`. Expected: PASS. If the shape in step 4 differs, read the output's real shape, check it against the config's extents and resolutions, and correct the test.

- [ ] **Step 9: Commit** — `git commit -m "Depend on the nzcvm engine and build test data with it"`

---

### Task 2: The standard settings

**Files:**
- Create: `nzcvm_webapp/nzcvm_webapp_backend/standard_settings.yaml`, `nzcvm_webapp/nzcvm_webapp_backend/settings.py`, `tools/compare_standard.py`, `tests/backend/test_settings.py`

**Interfaces:**
- Produces in `settings.py`:
  - `MAX_MODEL_BYTES = 2_000_000_000`, `MAX_SITES = 2000`, `MAX_WAITING = 10`, `MAX_SCRATCH_BYTES = 50_000_000_000`, `TOMOGRAPHY = "ep2020.zarr"`, `CRS = "EPSG:2193"`
  - `data_root() -> Path`: `NZCVM_DATA_ROOT`, default `/nzcvm`
  - `standard() -> dict`: the parsed `nzcvm:` section, a new copy at each call
  - `START: dict`: the form's start values (below)
  - `engine_version() -> str`: `importlib.metadata.version("nzcvm")`; `data_tag() -> str`: `NZCVM_DATA_TAG`, default `"unknown"`
- Produces: `tools/compare_standard.py WORKFLOW_REPO [REVISION]`: prints the differences between the file and `REVISION:workflow/default_parameters/root/defaults.yaml`, section `nzcvm`; exit 0 if there are none, 1 otherwise. `REVISION` defaults to `origin/pegasus`.

`START`:

```python
START = {
    "extent_x_km": 200.0, "extent_y_km": 200.0, "rotation": 0.0,
    "basins": True, "min_vs": 500.0, "taper": True, "offshore": True, "averaging": True,
    "general": {"depth_km": 30.0, "spacing_xy_m": 400.0, "spacing_z_m": 400.0, "format": "hdf5"},
    "emod3d": {"depth_km": 30.0, "spacing_m": 400.0, "topography": "tapered", "format": "emod3d"},
    "sw4": {"depth_km": 30.0, "finest_spacing_m": 200.0, "doubling_depths_km": [3.0, 25.0],
            "vs_floor": True, "format": "sfile"},
    "profiles": {"depth_m": 1000.0, "spacing_z_m": 10.0, "format": "csv"},
}
```

- [ ] **Step 1: Copy the section.** `git -C ~/src/workflow show origin/pegasus:workflow/default_parameters/root/defaults.yaml`, the `nzcvm:` section only, into `standard_settings.yaml`, unchanged, under a comment with the repository, the path and the full commit hash.

- [ ] **Step 2: Write the failing tests**

```python
def test_standard_layers_are_the_teams():
    layers = settings.standard()["layers"]
    assert [layer["type"] for layer in layers] == ["clamp", "backus", "coastline", "offshore", "ely", "query"]
    clamp = layers[0]
    assert clamp["clamps"]["vs"]["min"] == 500.0
    assert clamp["clamps"]["vs"]["floors"] == [{"elevation": 3000.0, "min": 1600.0}]
    assert clamp["clamps"]["qs"] == {"min": 0.05, "max": 0.05, "min_ref": "vs", "max_ref": "vs"}
    assert clamp["clamps"]["qp"] == {"min": 2.0, "max": 2.0, "min_ref": "qs", "max_ref": "qs"}
    assert (clamp["min_vp_vs_ratio"], clamp["max_vp_vs_ratio"]) == (1.73, 4.0)
    assert layers[1]["samples"] == 5 and layers[4]["depth_t"] == 350.0
def test_standard_is_a_new_copy_each_time(): ...           # changing one does not change the next
def test_compare_reports_no_difference_for_the_same_section(workflow_repo): ...   # exit 0, no output
def test_compare_names_a_changed_value(workflow_repo):     # depth_t 350 -> 400 in a second commit
    assert result.returncode == 1 and "depth_t" in result.stdout
```

`workflow_repo` is a git repository in `tmp_path` whose `defaults.yaml` wraps the file's content in `nzcvm:`.

- [ ] **Step 3: Run them.** `PYTEST tests/backend/test_settings.py -q`. Expected: FAIL, no module `settings`.
- [ ] **Step 4: Implement `settings.py` and `tools/compare_standard.py`.**
- [ ] **Step 5: Run them.** Expected: PASS. Then `python tools/compare_standard.py ~/src/workflow` prints nothing and exits 0.
- [ ] **Step 6: Commit** — `git commit -m "Copy the team's standard settings for the engine"`

---

### Task 3: A request, checked and turned into a config

**Files:**
- Create: `nzcvm_webapp/nzcvm_webapp_backend/model_request.py`, `tests/backend/test_model_request.py`

**Interfaces:**
- Consumes: `settings.standard()`, `settings.data_root()`, `settings.TOMOGRAPHY`, `settings.CRS`, `settings.MAX_SITES`.
- Produces:
  - `class Refused(ValueError)` with `.field: str | None`; `str(error)` is the sentence for the user.
  - `@dataclass(frozen=True) class ModelRequest` with one attribute for each key below; keys that do not belong to the purpose are `None`.
  - `parse(body: object) -> ModelRequest`, raising `Refused`.
  - `build_config(request: ModelRequest, root: Path) -> dict`, already validated by `VelocityModelConfig.from_dict`.
  - `OUTPUT_NAMES = {"hdf5": "model.h5", "zarr": "model.zarr", "emod3d": "emod3d", "sfile": "model.sfile", "csv": "profiles.csv"}`

Request keys:

| Key | For | Kind and range |
| --- | --- | --- |
| `purpose` | all | `"general"`, `"emod3d"`, `"sw4"`, `"profiles"` |
| `origin_lat`, `origin_lon` | all but profiles | number, -90 to 90 and -180 to 180 |
| `rotation` | all but profiles | number, -360 to 360; the page's convention, clockwise positive |
| `extent_x_km`, `extent_y_km` | all but profiles | number, 1 to 3,000 |
| `depth_km` | all but profiles | number, 0.1 to 1,000 |
| `spacing_xy_m`, `spacing_z_m` | general | number, 1 to 100,000; at most the extent or depth |
| `spacing_m`, `topography` | emod3d | as above; `"tapered"` or `"squashed"` |
| `finest_spacing_m`, `doubling_depths_km`, `vs_floor` | sw4 | number as above; two rising numbers over 0; boolean |
| `depth_m`, `spacing_z_m`, `sites` | profiles | 1 to 100,000; 1 to `depth_m`; 1 to 2,000 objects with `longitude`, `latitude` and `site` (1 to 40 of `A-Z a-z 0-9 _ . -`) |
| `basins`, `taper`, `offshore`, `averaging` | all | boolean |
| `min_vs` | all | number, 50 to 5,000 |
| `format` | all | general: `"hdf5"` or `"zarr"`; emod3d: `"emod3d"`; sw4: `"sfile"`; profiles: `"csv"` |

How the config is built:
- `metadata`: `{"title": "NZCVM web app, <purpose>"}`.
- `grid.surface`: `root/resources/dem.zarr`. `grid.chunks` from the standard settings. `grid.orientation`: `crs`, `origin_lon`, `origin_lat` and `azimuth`. Step 5 finds the mapping from `rotation` to `azimuth` with the footprint test.
- general: `type = "regular"`, extents and `thickness` in metres, `resolution_x = resolution_y = spacing_xy_m`, `resolution_z = spacing_z_m`.
- emod3d: `nx`, `ny`, `nz` = extent or depth in metres divided by `spacing_m`, rounded; `resolution`; `decay = {"type": topography}`.
- sw4: `refinements` named `fine`, `medium`, `coarse`: `finest`, twice and four times it, with bottoms at the two doubling depths and the model's depth. A block that would start at or below the model's depth is left out, and the last block ends at the model's depth. No `decay`.
- profiles: `type = "borehole"`, `depth`, `resolution_z`, `sites` inline, `projection = {"crs": CRS}`.
- layers: the standard list, in its order. `clamps.vs.min = min_vs`. `clamps.vs.floors` only for sw4 with `vs_floor`, as `[{"elevation": <first doubling depth in m>, "min": 1600.0}]`; otherwise the key is removed. `backus` only with `averaging`, `offshore` only with `offshore`, `ely` only with `taper`, `coastline` only if `offshore` or `taper`. Paths are rewritten from `/nzcvm` to `root`. `model_globs = ["*.zarr"]` with `basins`, else `[TOMOGRAPHY]`.

- [ ] **Step 1: Write the failing tests.** `general()`, `emod3d()`, `sw4()` and `profiles()` are helpers that return a valid body of each purpose with the start values.

```python
@pytest.mark.parametrize("body", [general(), emod3d(), sw4(), profiles()])
def test_start_values_are_accepted_and_the_engine_accepts_the_config(body, data_root):
    config = build_config(parse(body), data_root)
    VelocityModelConfig.from_dict(config)
def test_sw4_start_values_give_the_teams_layers(data_root):      # equal to settings.standard()["layers"], paths aside
def test_sw4_start_values_give_the_teams_half_hertz_grid(data_root):
    assert refinements == {"fine": {"resolution": 200.0, "bottom": 3000.0},
                           "medium": {"resolution": 400.0, "bottom": 25000.0},
                           "coarse": {"resolution": 800.0, "bottom": 30000.0}}
def test_shallow_sw4_model_has_one_block(data_root):             # depth_km 2 -> {"fine": {200.0, 2000.0}}
def test_floor_is_only_there_for_sw4_with_its_switch(data_root): # general: no "floors"; sw4 vs_floor False: no "floors"
def test_floor_moves_with_the_first_doubling_depth(data_root):   # doubling [5, 25] -> elevation 5000.0
def test_switched_off_steps_leave_their_layers_out(data_root):   # all three off -> ["clamp", "query"]
def test_coastline_stays_while_a_step_needs_it(data_root):       # taper only -> clamp, coastline, ely, query
def test_without_basins_only_the_tomography_is_queried(data_root):  # model_globs == ["ep2020.zarr"]
def test_emod3d_counts_come_from_extents_and_spacing(data_root):    # 200, 200, 30 km at 400 m -> 500, 500, 75
def test_every_path_is_under_the_data_root(data_root):           # walk the config; every str with "/" starts with str(data_root)
@pytest.mark.parametrize("key", ["surface", "model_path", "layers", "grid", "type", "OUTPUT_DIR"])
def test_unknown_key_is_refused(key):                            # Refused, .field == key
@pytest.mark.parametrize("key, value", [("depth_km", "30"), ("depth_km", True), ("depth_km", None),
    ("depth_km", [30]), ("depth_km", float("nan")), ("depth_km", float("inf")), ("depth_km", 1e400),
    ("basins", "yes"), ("purpose", "everything"), ("format", "sfile"), ("extent_x_km", 0), ("min_vs", -1)])
def test_value_of_the_wrong_kind_is_refused(key, value):         # Refused, .field == key
@pytest.mark.parametrize("body", [None, [], "x", 3])
def test_body_that_is_no_object_is_refused(body):                # Refused, .field is None
def test_missing_key_is_refused(): ...                           # .field == the key
def test_key_of_another_purpose_is_refused(): ...                # general with "sites"
def test_site_name_with_other_characters_is_refused(): ...       # "a;b", "", 41 characters
def test_2001_sites_are_refused(): ...
def test_spacing_larger_than_the_depth_is_refused(): ...
```

- [ ] **Step 2: Run them.** `PYTEST tests/backend/test_model_request.py -q`. Expected: FAIL, no module `model_request`.
- [ ] **Step 3: Implement `parse` and `build_config`.**
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Fix the rotation.** Add `test_rotation_turns_the_box_clockwise`: a 40 x 20 km general box with `rotation` 30 has, in `VelocityModel.from_config(...).geometry`, a long side whose bearing from north is 120° or 300°, within 1°. It fails or passes; make `azimuth` the function of `rotation` that passes it, and say in a comment what the page's rotation means.
- [ ] **Step 6: Commit** — `git commit -m "Check a request and build the engine's config from it"`

---

### Task 4: What the model will be

**Files:**
- Create: `nzcvm_webapp/nzcvm_webapp_backend/preview.py`, `tests/backend/test_preview.py`

**Interfaces:**
- Consumes: `model_request.ModelRequest`, `build_config`, `Refused`; `settings`.
- Produces:
  - `@dataclass(frozen=True) class Preview`: `grids: list[dict]` (each `{"name", "nx", "ny", "nz"}`), `points: int`, `bytes: int`, `seconds: int`, `footprint: list[list[float]] | None` (`[lon, lat]` corners, closed; `None` for profiles), `config: str`.
  - `preview(request: ModelRequest) -> Preview`, raising `Refused` for a model outside the extent (`.field` `"origin_lat"`, or `"sites"`) or over `MAX_MODEL_BYTES` (`.field` `None`).
  - `extent() -> list[list[float]]`: the tomography's extent in WGS84, closed.
  - `download_config(config: dict, root: Path) -> str`: TOML with every path under `root` written as `./resources/...` or `./models`, under a comment with the engine's version and the data's tag.
  - `as_json(preview: Preview) -> dict`.

`bytes` is the size of the engine's output before zipping. For `zarr` it is the size without compression. Find the bytes per point of each format by measuring, and keep them as named constants. `seconds` is a start-up time plus a time per point; use 10 s and 2e-7 s for now.

- [ ] **Step 1: Write the failing tests.** They set `NZCVM_DATA_ROOT` to `data_root` and use boxes inside the test data (centre 172.3, -43.6; 40 x 36 km).

```python
@pytest.mark.parametrize("body", [small_general("hdf5"), small_general("zarr"), small_emod3d(), small_sw4(), small_profiles()])
def test_generated_model_has_the_previewed_grids_and_size(body, tmp_path):
    seen = preview(parse(body))
    # run `nzcvm generate` on build_config(...), into OUTPUT_NAMES[format]
    assert grids_of(output) == seen.grids
    assert 0.9 * size_of(output) <= seen.bytes
    if body["format"] != "zarr":
        assert seen.bytes <= 1.5 * size_of(output)
def test_downloaded_config_reproduces_the_model(tmp_path):      # run it with cwd=data_root: datasets equal
def test_downloaded_config_has_no_path_of_this_computer(): ...  # str(data_root) not in config; "./models" in it
def test_downloaded_config_names_the_engine_and_the_data(monkeypatch): ...   # first lines hold both
def test_footprint_is_the_engines(): ...                        # equal to VelocityModel.from_config(...).geometry in WGS84, to 1e-6°
def test_generated_grid_lies_within_one_cell_of_the_footprint(tmp_path):
    # a general box turned by 30°: every outermost node of grids/grid x, y is within one spacing of the footprint's edge
def test_profiles_have_no_footprint(): ...
def test_box_with_one_corner_outside_the_extent_is_refused():   # rotate a box at the extent's edge
    assert error.field == "origin_lat" and "extent" in str(error)
def test_site_outside_the_extent_is_refused(): ...              # .field == "sites", names the site
def test_model_over_the_limit_is_refused(monkeypatch):          # MAX_MODEL_BYTES 1000
    assert "GB" in str(error) or "MB" in str(error)
def test_preview_takes_under_two_seconds(): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL, no module `preview`.
- [ ] **Step 3: Implement.** Grids and footprint come from `VelocityModel.from_config(VelocityModelConfig.from_dict(config))`: `.to_datatree()["grids"]` and `.geometry`. The extent comes from `models/<TOMOGRAPHY>`.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "Tell what a request's model will be, from the engine itself"`

---

### Task 5: The basins' outlines

**Files:**
- Create: `nzcvm_webapp/nzcvm_webapp_backend/outlines.py`, `tests/backend/test_outlines.py`

**Interfaces:**
- Produces: `write(models: Path, destination: Path) -> int`, the number of features; `python -m nzcvm_webapp.nzcvm_webapp_backend.outlines DESTINATION` writes for `settings.data_root() / "models"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_each_basin_has_a_feature_with_its_name(data_root, tmp_path):
    assert names == ["gully", "terrace"]                   # the tomography has none
def test_outlines_are_in_degrees(data_root, tmp_path): ... # every lon 165..180, every lat -48..-34
def test_file_stays_under_the_limit_with_many_vertices(tmp_path):
    # 75 meshes whose outlines have 2,000 vertices each
    assert destination.stat().st_size < 1_000_000
def test_simplified_outline_stays_close(tmp_path): ...     # Hausdorff distance to the original under 500 m
def test_mesh_without_an_outline_is_left_out(tmp_path): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL, no module `outlines`.
- [ ] **Step 3: Implement.** `nzcvm.models.mesh.read_mesh_geometry`, pyproj to WGS84, shapely `simplify` with a tolerance that rises until the file fits, coordinates rounded to 5 decimals.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "Draw the basins' outlines from the engine's meshes"`

---

### Task 6: Runs of the new engine

**Files:**
- Modify: `nzcvm_webapp/nzcvm_webapp_backend/runs.py`, `nzcvm_webapp/nzcvm_webapp_backend/run_model.py`, `nzcvm_webapp/nzcvm_webapp_backend/helpers.py`, `tests/backend/test_runs.py`

**Interfaces:**
- Consumes: `ModelRequest`, `build_config`, `OUTPUT_NAMES`, `preview.preview`, `preview.download_config`, `settings`.
- Produces in `runs.py`:
  - `class Busy(RuntimeError)`.
  - `start(request: ModelRequest) -> str`, raising `Refused` or `Busy`.
  - `state`, `zip_path`, `download_name` as now. The download's name is `nzcvm_<purpose>_<time in UTC>.zip`.
- Run folder, besides the files named in the Global Constraints: `engine.toml` (what the engine runs), `nzcvm.toml` (the config for the user), `expected.json` (the previewed grids, the output's name, the reserved bytes), `number` (the order of arrival).
- Environment: `NZCVM_MAX_RUNS` (2), `NZCVM_RUN_LIMIT_SECONDS` (1800), `NZCVM_KEEP_SECONDS` (7200), `NZCVM_THREADS` (8).

Rules:
- Admission is one step under `scratch/admission.lock`: remove runs that ended more than `NZCVM_KEEP_SECONDS` ago; refuse with `Busy` if `MAX_WAITING` runs wait; reserve twice the previewed bytes; while the finished runs' sizes plus the unfinished runs' reservations plus this one pass `MAX_SCRATCH_BYTES`, remove the oldest finished run; if none is left, `Busy`.
- A waiting run takes a free place only if no waiting run has a smaller `number`.
- The engine is `nzcvm generate engine.toml nzcvm_output/<name> --n-threads $NZCVM_THREADS`, under `timeout` and in its own process group, as now.
- A run fails, with a reason in `failed`, if the engine's status is not 0, if the output is missing, if its grids differ from `expected.json`, or if its size is over twice the previewed bytes.
- The zip holds the output, as a folder if it is one, and `nzcvm.toml`.

- [ ] **Step 1: Change the stand-in engine of `test_runs.py`** to a command `nzcvm` that takes `generate CONFIG OUTPUT --n-threads N` and behaves as the test says. Keep every test whose behaviour still exists; delete the three for the old address and `test_missing_field_is_refused`; change `test_old_finished_runs_are_removed` to the default of 7,200 s.

- [ ] **Step 2: Write the failing tests**

```python
def test_waiting_runs_start_in_the_order_of_their_arrival(runs): ...   # 1 place, 4 runs: started in order
def test_eleventh_waiting_run_is_refused(runs): ...                    # Busy; the ten are untouched
def test_oldest_finished_model_makes_room(runs, monkeypatch): ...      # MAX_SCRATCH_BYTES for two: the third removes the first
def test_run_is_refused_while_unfinished_runs_fill_scratch(runs, monkeypatch): ...   # Busy
def test_two_requests_at_once_cannot_both_take_the_last_room(runs, monkeypatch): ... # 20 threads, room for 1: 1 id, 19 Busy
def test_model_larger_than_twice_its_estimate_fails(runs): ...         # "failed", reason names the size; output removed
def test_model_with_other_grids_than_previewed_fails(runs): ...
def test_engine_gets_the_thread_count(runs, monkeypatch): ...          # NZCVM_THREADS 3 -> "--n-threads 3"
def test_engine_runs_a_config_with_the_data_folders_paths(runs): ...   # engine.toml: surface under the data root
def test_zip_holds_the_model_and_the_users_config(runs): ...           # nzcvm.toml has "./models", no absolute path
@pytest.mark.parametrize("body", [small_general("zarr"), small_emod3d(), small_sw4(), small_profiles()])
def test_real_engine_delivers_each_kind_of_output(real_runs, body): ...   # state "done"; the zip opens; names as OUTPUT_NAMES
```

`real_runs` uses the real `nzcvm` and the `data_root` fixture.

- [ ] **Step 3: Run them.** `PYTEST tests/backend/test_runs.py -q`. Expected: the new tests FAIL.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run the backend tests.** `PYTEST tests/backend -q -n 8`. Expected: PASS.
- [ ] **Step 6: Commit** — `git commit -m "Run the nzcvm engine in the background, in order and within limits"`

---

### Task 7: The addresses

**Files:**
- Modify: `nzcvm_webapp/nzcvm_webapp_backend/app.py`, `nzcvm_webapp/nzcvm_webapp_backend/startup.sh`
- Create: `tests/backend/test_app.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `GET api/settings` → `{"engine", "data", "start": settings.START, "limits": {"model_bytes", "sites"}, "extent"}`
  - `GET api/outlines` → the file from `NZCVM_OUTLINES_DIR/outlines.geojson`
  - `POST api/preview` → 200 with `preview.as_json(...)`, or 400
  - `POST api/runs` → 202 `{"id"}`, 400, or 503 with the busy sentence
  - `GET api/runs/<uuid>` and `GET api/runs/<uuid>/download`: as `run-nzcvm/<uuid>` answers now
  - `POST run-nzcvm`, `POST run-nzcvm/start` → 410 `{"error": "This page is out of date. Reload it."}`

- [ ] **Step 1: Write the failing tests**

```python
def test_settings_give_start_values_limits_and_versions(client): ...
def test_preview_answers_with_grids_and_config(client): ...
def test_refused_request_names_its_field(client):
    assert response.status_code == 400 and response.json == {"error": ANY_SENTENCE, "field": "depth_km"}
@pytest.mark.parametrize("data, content_type", [(b"{", "application/json"), (b"x=1", "application/x-www-form-urlencoded"), (b"", None)])
def test_body_that_is_not_json_is_refused_not_an_error(client, data, content_type): ...   # 400 on preview and runs
def test_run_follows_a_request(client): ...                 # 202, then "done", then the zip
def test_busy_site_says_so(client, monkeypatch): ...        # 503 and the sentence
@pytest.mark.parametrize("address", ["run-nzcvm", "run-nzcvm/start"])
def test_old_addresses_ask_for_a_reload(client, address):
    assert response.status_code == 410 and response.json["error"] == "This page is out of date. Reload it."
def test_outlines_are_served(client): ...
def test_no_cors_header_is_sent(client): ...
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** `startup.sh` writes the outlines before gunicorn starts.
- [ ] **Step 4: Run the backend tests.** Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "Serve settings, previews and runs, and retire the old addresses"`

---

### Task 8: The form and what the model will be

**Files:**
- Modify: `index.html`, `css/styles.css`, `js/formHandler.js`, `js/apiClient.js`, `js/geojsonHandler.js`, `js/utils.js`, `js/locationUpload.js`, `tests/page/stand_in_site.py`, `tests/page/test_page.py`

**Interfaces:**
- Consumes: `GET api/settings`, `GET api/outlines`, `POST api/preview`.
- Produces, for Task 9 and for `tests/live/check_page.py`:
  - `collectRequest(): object` in `js/formHandler.js`: the request for the form as it stands.
  - `window.lastPreview`: the last answer of `preview`, or `null` while a request is refused or under way.
  - Element ids: radio buttons `name="purpose"`; `depth-km`, `spacing-xy-m`, `spacing-z-m`, `spacing-m`, `topography`, `finest-spacing-m`, `doubling-1-km`, `doubling-2-km`, `vs-floor`, `depth-m`, `profile-spacing-z-m`, `basins`, `min-vs`, `taper`, `offshore`, `averaging`, radio buttons `name="format"`; `grid-dims-display`, `grid-total-display`, `grid-modelsize-display`, `grid-runtime-display`; `engine-version`; `engine-note`. `origin-lat`, `origin-lon`, `extent-x`, `extent-y` and `rotation` keep their ids.
  - A field's refusal appears in `.field-error[data-for="<request key>"]`; one without a field in `#status-message`.
  - The footprint is a Leaflet polygon with the class `model-footprint`.
  - `window.uploadedSites`: the uploaded sites as `[{longitude, latitude, site}]`, empty when there are none.

- [ ] **Step 1: Make the stand-in site answer the new addresses**, with `settings` and `outlines` from fixed data and `preview` from a function that the test sets. It records every request body.

- [ ] **Step 2: Write the failing tests**

```python
def test_page_loads_without_script_errors(page): ...
def test_form_starts_with_the_servers_values(page): ...       # general selected; 200, 200, 30, 400, 400; HDF5
@pytest.mark.parametrize("purpose, shown, hidden", [
    ("general", ["spacing-xy-m", "spacing-z-m"], ["spacing-m", "finest-spacing-m", "depth-m", "vs-floor"]),
    ("emod3d", ["spacing-m", "topography"], ["spacing-xy-m", "finest-spacing-m", "depth-m"]),
    ("sw4", ["finest-spacing-m", "doubling-1-km", "doubling-2-km", "vs-floor"], ["spacing-m", "depth-m"]),
    ("profiles", ["depth-m", "profile-spacing-z-m"], ["extent-x", "rotation", "depth-km", "spacing-m"])])
def test_purpose_decides_the_fields(page, purpose, shown, hidden): ...
def test_changing_the_purpose_sets_its_start_values(page): ...   # sw4: 200 m, 3 and 25 km, floor on
def test_request_has_only_the_purposes_keys(page, site): ...     # for each purpose: the keys of Task 3's table, numbers as numbers
def test_grid_size_and_time_come_from_the_server(page, site): ...   # "226 x 226 x 51", "2.6 million", "104 MB", "15 s"
def test_two_sw4_grids_are_both_shown(page, site): ...
def test_preview_is_asked_again_after_a_change_but_not_at_every_key(page, site): ...   # typing "12345": at most 2 requests
def test_refusal_is_shown_beside_its_field_and_the_button_is_off(page, site): ...
def test_refusal_goes_when_the_value_is_corrected(page, site): ...
def test_late_answer_to_an_older_request_is_ignored(page, site): ...
def test_footprint_from_the_server_is_drawn(page, site): ...     # .model-footprint has the answer's corners
def test_basins_switch_hides_the_outlines(page): ...
def test_profiles_hide_the_box_and_use_the_uploaded_sites(page, site): ...   # request "sites" == the file's rows
def test_profiles_without_sites_say_what_is_missing(page): ...   # "Upload a file of sites first."
def test_engine_and_data_versions_are_shown(page): ...
def test_note_about_the_new_engine_is_shown(page): ...           # mentions m/s
def test_copy_and_download_give_the_servers_config(page, site): ...
def test_locations_can_be_uploaded(page): ...                    # kept
```

Delete the tests about the version list, km/s, the extra depth level, the hour's estimate and the default grid.

- [ ] **Step 3: Run them.** `PYTEST tests/page -q`. Expected: the new tests FAIL.
- [ ] **Step 4: Implement.** The form's rows carry `data-purposes="general emod3d sw4"` and the page shows the rows of the chosen purpose. `utils.js` loses `calculateGridPoints` and `calculateApproxRunTime`. `apiClient.js` loses `getConfigurationDataForFile` and takes the config text from `window.lastPreview`. `geojsonHandler.js` loads `outlines` once and draws it while "Basins" is on. `locationUpload.js` keeps its parsing and exposes the uploaded sites as `window.uploadedSites` (`[{longitude, latitude, site}]`), naming unnamed sites `site_1`, `site_2`, and so on.
- [ ] **Step 5: Run them.** Expected: PASS.
- [ ] **Step 6: Commit** — `git commit -m "Build the form around the model's purpose"`

---

### Task 9: Generating from the new form

**Files:**
- Modify: `js/apiClient.js`, `tests/page/stand_in_site.py`, `tests/page/test_page.py`

**Interfaces:**
- Consumes: `collectRequest()`, `window.lastPreview`; `POST api/runs`, `GET api/runs/<id>`, `GET api/runs/<id>/download`.

- [ ] **Step 1: Point the stand-in site's run addresses** at `api/runs`, and let it answer 410 on `run-nzcvm/start`.

- [ ] **Step 2: Write the failing tests**

```python
def test_generate_sends_the_forms_request_to_runs(page, site): ...      # the body equals the last preview's request
def test_countdown_starts_from_the_servers_estimate(page, site): ...    # seconds 90 -> "1:30"
def test_busy_site_is_explained(page, site): ...                        # 503 -> the sentence in #status-message
def test_refusal_at_the_start_is_shown(page, site): ...                 # 400 with a field -> beside the field
def test_reload_request_is_shown(page, site): ...                       # 410 -> "This page is out of date. Reload it."
def test_download_is_named_by_the_server(page, site): ...               # Content-Disposition's name is kept
```

Keep the nine tests about waiting, lost contact, sleep, hidden tabs, queues and dead runs, with the new addresses.

- [ ] **Step 3: Run them.** Expected: the new tests FAIL.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run the whole suite.** `PYTEST -q -n 8`. Expected: PASS.
- [ ] **Step 6: Commit** — `git commit -m "Generate models from the new form"`

---

### Task 10: The image and the release scripts

**Files:**
- Modify: `nzcvm_webapp/nzcvm_webapp_backend/Dockerfile`, `nzcvm_webapp/nzcvm_webapp_frontend/nginx.conf`, `deploy/mantle/compose.yml`, `deploy/mantle/container-service.sh`, `deploy/mantle/install-public.sh`, `deploy/mantle/rollback-public.sh`, `deploy/mantle/fetch-data.sh`, `deploy/mantle/make-bundle.sh`, `tests/mantle/*`
- Create: `deploy/mantle/releases/20261220/{deployment.env,nzcvm_webapp.service}`

**Interfaces:**
- Produces in `deployment.env` of a release: `NZCVM_WEBAPP_RELEASE_ID=20261220`, `NZCVM_WEBAPP_PREVIOUS_RELEASE_ID=20261219`, the two image ids, `NZCVM_WEBAPP_DATA_NAME=nzcvm-<tag>`, `NZCVM_WEBAPP_DATA_MARKER=resources/dem.zarr/zarr.json`, `NZCVM_WEBAPP_CHECK_PATH=api/settings`, `NZCVM_WEBAPP_ENGINE_VERSION=<version>`, `NZCVM_WEBAPP_DATA_TAG=<tag>`. `NZCVM_WEBAPP_MODEL_VERSIONS` goes.
- A release folder whose `deployment.env` has no `NZCVM_WEBAPP_DATA_MARKER` or `NZCVM_WEBAPP_CHECK_PATH` counts as having `nzcvm_registry.yaml` and `model-versions/list`.
- `fetch-data.sh TAG DEST`: downloads `models-TAG.zip`, `resources-TAG.zip` and their `.sha256` from `${NZCVM_RELEASES_URL:-https://github.com/ucgmsim/nzcvm/releases/download}/TAG/`, checks them, and unpacks them into `DEST/models` and `DEST/resources`.
- The backend container gets the data at `/nzcvm`, read-only, and `NZCVM_DATA_TAG`.

- [ ] **Step 1: Write the failing tests.** The fake server starts with release 20261219 live, its data folder `nzcvm_data-c547c43` with `nzcvm_registry.yaml`, and its site answering `model-versions/list`.

```python
# test_container_service.py
def test_prepare_needs_the_releases_marker_file(mantle): ...          # without resources/dem.zarr/zarr.json: exit 1, names it
def test_trial_asks_the_releases_check_address(mantle): ...           # requests "api/settings", not "model-versions/list"
def test_trial_refuses_another_engine_version(mantle): ...            # settings says 2026.12.4: exit 1, names both
def test_trial_refuses_another_data_tag(mantle): ...
# test_install.py
def test_last_check_asks_the_new_releases_address(mantle): ...
def test_update_from_release_2_ends_with_the_way_back(mantle): ...    # "To return to release 20261219:"
def test_failed_switch_returns_to_release_2_and_checks_its_address(mantle): ...   # "model-versions/list" is asked on 8888
# test_rollback.py
def test_rollback_to_release_2_looks_for_its_marker_and_address(mantle): ...
def test_rollback_to_a_release_with_its_own_settings_uses_them(mantle): ...       # previous has CHECK_PATH=api/settings
# test_bundle.py
def test_fetch_unpacks_checked_zips(tmp_path, releases_server): ...   # DEST/models and DEST/resources
def test_fetch_refuses_a_zip_that_does_not_match_its_checksum(tmp_path, releases_server): ...   # exit 1, no DEST
def test_fetch_refuses_a_file_that_would_land_outside(tmp_path, releases_server): ...           # an entry "../x"
# test_release_files.py
def test_release_20261220_names_one_engine_and_its_data(): ...        # DATA_NAME == "nzcvm-" + DATA_TAG; the lock has ENGINE_VERSION
```

- [ ] **Step 2: Run them.** `uv run -q --no-project --with pytest --with pytest-xdist pytest tests/mantle -q -n 10`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement the scripts.** The health check in `compose.yml` asks `api/settings`. Nothing else in their logic changes.
- [ ] **Step 3a: `nginx.conf`.** One location `/api/` with the settings that `/run-nzcvm` has now (no buffering, the long time limits), in place of `/geojson/` and `/model-versions/`. `/run-nzcvm` stays, so that the backend's 410 reaches an old page. Task 11 checks both through nginx.
- [ ] **Step 4: Write the Dockerfile.** `FROM python:3.13-slim-bookworm@sha256:<the digest docker pull reports>`; the rest as now. `startup.sh`: `--workers 2 --threads 32 --timeout 120`, as now.
- [ ] **Step 5: Build and check**

```bash
docker build -t nzcvm-backend:dev -f nzcvm_webapp/nzcvm_webapp_backend/Dockerfile .
docker run --rm nzcvm-backend:dev sh -c 'nzcvm generate --help >/dev/null && timeout --version | head -1 && python -c "import nzcvm_webapp.nzcvm_webapp_backend.app"'
```

Expected: a `timeout (GNU coreutils)` line and exit 0.

- [ ] **Step 6: Run the script tests and `shellcheck`.** Expected: PASS, clean.
- [ ] **Step 7: Commit** — `git commit -m "Release the nzcvm engine with its own data and check address"`

---

### Task 11: Preview and rehearsal with the real data

**Files:**
- Modify: `tests/live/check_site.py`, `tests/live/check_page.py`, `tests/live/preview_release.sh`, `tests/live/rehearse_update.sh`, `tests/test_check_site.py`, `deploy/mantle/releases/20261220/deployment.env`
- Create: `deploy/mantle/releases/20261220/data.sha256`
- Delete: `tests/live/small_model.json`

**Interfaces:**
- `check_site.py model URL FOLDER [--purpose P] [--format F] [--extent KM] [--depth KM]` requests a model with the start values of the purpose, small unless told otherwise, and extracts it. `compare-models` compares the datasets of two outputs of the same kind.

- [ ] **Step 1: Write the failing tests** in `tests/test_check_site.py` for the new request, for each purpose's extraction, and for a 410. Run them: FAIL. Implement. Run them: PASS.
- [ ] **Step 2: Fetch the data.** `deploy/mantle/fetch-data.sh <tag> <scratchpad>/nzcvm-<tag>`, and write `data.sha256` from it as for release 2.
- [ ] **Step 3: Build both images from a clean tree, and write their ids** into `deployment.env`.
- [ ] **Step 4: Change `preview_release.sh`** to check, on the two containers with the real data:
  - `api/settings` reports the pinned engine and data;
  - every purpose and format generates through `check_site.py`, and each output opens;
  - the general model equals what `nzcvm generate` writes outside the image from the zip's `nzcvm.toml`;
  - `check_page.py` passes: every purpose in Chrome, and for a 20 x 20 km box turned by 30° the page's own rectangle and the server's footprint differ by less than 300 m at each corner;
  - a model just under 2 GB arrives over a connection limited to 20 MB/s, with nothing stored by nginx;
  - 13 requests at once give 2 running, 10 waiting and one 503, and all 12 arrive;
  - a killed engine leaves no process and a "failed" run;
  - `POST run-nzcvm/start` with release 2's body gets 410 with the sentence, and release 2's own page, from its image, shows it;
  - 200 previews at once are all answered within 30 s, while `api/settings` is answered within 2 s.
- [ ] **Step 5: Run it.** Expected: `PASS`. Measure the engine's times for 2.6, 19 and 64 million points in the container, set the two constants of `seconds` from them times 1.5, and rebuild if they changed.
- [ ] **Step 6: Change `rehearse_update.sh`** to start from a copy of release 20261219 as installed on Mantle (`rsync` from `mantle:/mnt/new_data/web_apps/nzcvm_webapp/releases/20261219/`), with release 2's images and data from the workstation, and to run: the update; the rollback to release 2, after which `model-versions/list` answers; the update again; a failing start, which must return to release 2 by itself.
- [ ] **Step 7: Run it** with Compose v5 and with Compose 2.35.1. Expected: `PASS` twice.
- [ ] **Step 8: Commit** — `git commit -m "Pin release 20261220 and preview it on real data"`

---

### Task 12: Documents, CI and leftovers

**Files:**
- Modify: `readme.md`, `deploy/mantle/README.md`, `docker-compose.yml`, `.github/workflows/deptry.yml`, `.dockerignore`
- Create: `.github/workflows/tests.yml`
- Delete: `nzcvm_webapp.service` (top of the repo)

- [ ] **Step 1: `readme.md`.** What the app does; the four purposes and their outputs; the output's layout, with a link to the engine's README; how to run a downloaded config; local development with `tests/synthetic_data.sh` and `docker compose up`; how to update the engine and the standard settings (`tools/compare_standard.py`). The old server instructions go.
- [ ] **Step 2: `deploy/mantle/README.md`.** The data's new source and folder, the new keys of `deployment.env`, the way back to release 2, and that release 1 can no longer be returned to.
- [ ] **Step 3: `docker-compose.yml`** mounts a data folder from `NZCVM_DATA_ROOT` and builds both images. Check: with the synthetic data, `docker compose up --build` serves a page that generates a model.
- [ ] **Step 4: CI.** `tests.yml` runs, on pull requests, the backend, page and script tests with Python 3.13. The deptry workflow moves to Python 3.13.
- [ ] **Step 5: Run everything.** `PYTEST -q -n 8`, `ruff check .`, `ruff format --check`, `shellcheck`, deptry. Expected: all clean.
- [ ] **Step 6: Commit** — `git commit -m "Document release 3 and test pull requests"`

Then one independent review of the whole branch, before Task 13.

---

### Task 13: The release

Stop at the first result that differs from what is expected.

- [ ] **Step 1 (Andrew, Mantle): make room.** He sends the output of

```bash
sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock ps --all
sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock image ls --all
df -h /
```

The implementer names the two `-pre-move` containers and the images of release 1 to remove, with the exact commands. The images of release 2 stay: they are the way back.

- [ ] **Step 2 (implementer):** save the live site with `check_site.py save`; stage the bundle; fetch the data on Mantle with `fetch-data.sh`; verify both against their checksums.
- [ ] **Step 3 (Andrew):** read the changed scripts, then `install-public.sh --check`. Expected: "Every check passed. Nothing was changed."
- [ ] **Step 4 (Andrew):** at a quiet moment, `install-public.sh`. Expected: ends with "To return to release 20261219: ...".
- [ ] **Step 5 (implementer):** through the public address: `api/settings` reports the pinned versions; one model of each purpose, the general one equal to the preview's; a model near 2 GB arrives; `check_page.py` passes. On Mantle: no mount of the old drive, data read-only on `tank`, the RAID's error count still 1023, free space on `/`. Compare the times with the page's estimates and report the difference; if an estimate is off by more than a third, propose new constants for the next release.
- [ ] **Step 6 (Andrew, browser):** one model of each purpose with the page's own buttons.
- [ ] **Step 7 (implementer):** update the design's status and the project notes; remove the staged copy; ask Andrew about pushing the branch and opening a pull request, about telling his group, and about passing the two questions for Jake on.

If anything is wrong after step 4, Andrew runs:

```bash
sudo bash /mnt/new_data/web_apps/nzcvm_webapp/releases/20261220/rollback-public.sh
```
