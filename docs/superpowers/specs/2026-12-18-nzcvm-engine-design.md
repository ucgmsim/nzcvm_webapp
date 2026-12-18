# NZCVM web app: Jake's `nzcvm` engine and a form built around it

Design, 18 December 2026. Status: approved by Andrew on 18 December 2026, and
live as release 20261220 since 19 December 2026, 08:00 NZDT, and as release
20261221, without the page's note about the change, since 08:53. The plan is
`docs/superpowers/plans/2026-12-18-release-3-nzcvm-engine.md`.

This is release 3 of the work that began with
`2026-12-17-mantle-move-and-refresh-design.md`. It replaces the "Release 3:
hardening" that the earlier design planned: the hardening is part of this
release now.

## Why

The team is moving its velocity models to a new engine,
[`ucgmsim/nzcvm`](https://github.com/ucgmsim/nzcvm), written by Jake Faulkner
since September 2026. The simulation workflows already use it. On 18 December
2026 Jake asked Andrew to make sure the web app uses it too, and Andrew decided
that it replaces the old engine in the app, with a form that offers the options
which make sense for it.

The web app (<https://quakecoresoft.canterbury.ac.nz/nzcvm_webapp/>) runs
`velocity_modelling` 2026.10.2 since release 2. Its form is built around that
engine: numbered model versions, its topography types, its config keys.

The users are the researchers in Andrew's group.

## Goals

1. Every model the site generates comes from `nzcvm`. `velocity_modelling` and
   `nzcvm_data` leave the app.
2. The form starts with what the model is for, and shows the settings that
   belong to that purpose: a general grid, an EMOD3D model, an SW4 model, or
   profiles at sites.
3. The defaults are the team's standard settings for the engine, so a model
   from the site matches one from the team's workflow for the same box.
4. The server builds the engine's config itself, from numbers that it has
   checked. It runs nothing that a visitor wrote.
5. What the page says about a model (grid, number of points, size) is what the
   engine will produce.
6. The engine and its data are pinned per release, as images and data are now.

## Non-goals

- The numbered versions (2.02 to 2.09, 3.01 EP2010 and EP2020). The engine has
  one current model: EP2020 tomography with 75 basin and near-surface meshes.
  Release 2 stays on Mantle as the way back, not as a second engine.
- Everything the engine can do. Left out of the form: random perturbations
  (`von_karman`), custom layers and plugins, a custom offshore profile, a
  choice of single basins, the `linear` and `sleve` topography decays, SW4
  without topography, the Chile data, Parquet output. A user who needs one of
  these downloads the config from the page, edits it and runs the engine.
- A viewer for the results.
- Accounts, or a history of earlier models.
- Changes to Mantle beyond this app's folder, its Docker store and its unit.

## Anti-goals

- The server runs a config, a path or a layer name that came from a request.
- The page shows a grid or a size that differs from what the engine writes.
- The defaults drift from the team's without anyone noticing.
- A file is delivered that is not a whole model.
- Scripts written for release 2's downloads fail without the user being told
  why.

## What was checked (18 December 2026, workstation, engine v2026.12.5)

**The engine**

- PyPI package `nzcvm`, Python 3.13 or newer, with a Rust extension that comes
  as a wheel. Five releases in December 2026.
- A clean install fails at import: `zfpy` 1.0.1.post0 has a version string that
  `numcodecs` cannot parse. `zfpy==1.0.1` works. `ucgmsim/workflow` has
  `constraint-dependencies = ["zfpy!=1.0.1.post0"]` for the same reason.
- A config has `metadata`, a `grid` and an ordered list of `layers`. Grid types:
  `regular`, `emod3d`, `sw4`, `borehole`. Layers: `clamp`, `backus`,
  `coastline`, `offshore`, `ely`, `von_karman`, and `query`, which is last.
- Every path in a config (`surface`, `vs30`, `coastline`, `model_path`, a sites
  file) is opened by the engine, and a layer's `type` can name a plugin.
- `VelocityModel.from_config(config).to_datatree()` gives the grid's exact
  dimensions in 0.1 to 0.2 s, without generating anything.
- The origin of a volumetric grid is the centre of its box. `azimuth` is
  clockwise from north.

**The data**, as assets of each GitHub release, each with a `.sha256`

- `models-v2026.12.5.zip` (134 MB; 180 MB unpacked): `ep2020.zarr` and 75 basin
  or near-surface meshes.
- `resources-v2026.12.5.zip` (992 MB; 1.0 GB unpacked): `dem.zarr`,
  `vs30.zarr`, `coastline.wkb.gz`.
- Each of the 75 meshes stores its outline as WKB in the Zarr attribute
  `geometry`, in EPSG:2193 (`nzcvm.models.mesh.read_mesh_geometry`); together
  152,000 vertices. `ep2020.zarr` has no outline; it has `aabb` and
  `transform` attributes.

**Speed and size**, 8 cores

| Grid | Points | Time | Memory | Output |
| --- | --- | --- | --- | --- |
| `regular`, 90 x 90 x 20 km at 400 m | 2.6 million | 7.3 s | 2.0 GB | `.h5` 104 MB, Zarr 46 MB |
| `regular`, 200 x 200 x 30 km at 400 m | 19 million | 14.7 s | 2.0 GB | `.h5` 728 MB |
| `regular`, 300 x 300 x 45 km at 400 m (the page's default today) | 64 million | 13.6 s | 2.5 GB | Zarr 1.1 GB |
| `emod3d`, 225 x 225 x 50 at 400 m | 2.5 million | 7.5 s | 2.0 GB | three files, 29 MB |
| `sw4`, 90 x 90 km, 200 m to 5 km, 400 m to 20 km | 8.7 million | 6.9 s | 2.0 GB | `.sfile` 227 MB |
| `borehole`, 2 sites, 2 km at 10 m | 402 | 7.1 s | 2.0 GB | `.csv` 44 kB |

About 7 s and 2 GB of every run go on loading the models. `velocity_modelling`
needs about 110 s for the first row. The `.h5` is not compressed: 40 bytes per
point.

- Output of `regular`, `emod3d` and `sw4` grids as `.h5` or Zarr: groups
  `grids/<name>` (`x`, `y`, `z`, `depth`) and `qualities/<name>` (`vp`, `vs`,
  `rho`, `qp`, `qs`, `alpha`), in metres and m/s, in EPSG:2193. Release 2's
  downloads have `properties/{vp,vs,rho,inbasin}` in km/s.
- A box far outside New Zealand does not fail. The engine fills it from the
  offshore profile.

**The team's standard settings**: the `nzcvm:` section of
`workflow/default_parameters/root/defaults.yaml` in `ucgmsim/workflow` (default
branch `pegasus`, commit `239623f`). In order: `clamp` (Vs at least 500 m/s; Vs
at least 1600 m/s below an elevation of 3000 m; Qs = 0.05 Vs; Qp = 2 Qs; Vp/Vs
from 1.73 to 4), `backus` with 5 samples, `coastline`, `offshore` with a 1-D
profile and three basin depths, `ely` with `depth_t` 350, `query` over
`*.zarr`. Its paths start with `/nzcvm/`. The SW4 versions refine at 3 km and
25 km: 100, 200 and 400 m at 1 Hz; 200, 400 and 800 m at 0.5 Hz.

**The app** (release 2, on `main`)

- Background runs (`runs.py`, `run_model.py`): at most two at once, a time
  limit, the zip kept for 24 hours, everything under `scratch/` on the new
  drive. The page starts a run, asks for its state and downloads the zip.
- `app.py` turns a request into the old engine's `nzcvm.cfg`, which
  `helpers.py` writes. `model_versions.py` and `generate_model_outlines.py` (1,211 lines) read
  the old engine's version files and `nzcvm_data`.
- The page works out the grid and the size in `js/utils.js`, and writes the
  config for its copy and download buttons in JavaScript.
- `js/locationUpload.js` shows uploaded station files on the map. Nothing else
  uses them.
- Still in the repo from before the move: `nzcvm_webapp.service` at the top,
  the old server instructions in `readme.md`, and `flask_cors`.
- Mantle's system disk has about 6 GB free. The app's Docker store holds the
  images of releases 1 and 2 and two stopped `-pre-move` containers.

## Approaches

1. **The server builds the config (chosen).** The page sends a purpose and
   numbers. The backend checks them, builds a `VelocityModelConfig` with the
   engine's own classes, adds the standard layers from a defaults file in the
   app, and runs `nzcvm generate` as a background run. The same code answers
   the page's questions about grid and size.
2. **The page writes the config and the server runs it.** Less code on the
   server, but the server would run a file that a visitor wrote, with paths and
   layer names in it, and the page would have to copy the engine's grid
   arithmetic. Rejected.
3. **The backend imports `ucgmsim/workflow` to build configs.** The defaults
   would always be the team's, but the app would carry the whole simulation
   workflow, which changes daily, depends on the old engine too, and builds
   domains around ruptures. Rejected. Its defaults are copied, with the commit
   they came from.

One release, not two. A release that swapped the engine under today's form
would need throw-away translations of the version list and topography types.

Andrew chose "by purpose" for the form on 18 December 2026, over a
like-for-like form and a form with every setting, and left the way of building
it to Claude.

## Design

### The form

The form opens with the purpose. The other fields follow from it.

| Purpose | Engine grid | Grid fields | Output |
| --- | --- | --- | --- |
| General grid (selected at the start) | `regular` | depth (km), X-Y spacing (m), Z spacing (m) | HDF5 (`.h5`, at the start) or Zarr |
| EMOD3D | `emod3d` | depth (km), spacing (m), topography: tapered (at the start) or squashed | `rho3dfile.d`, `vp3dfile.p`, `vs3dfile.s` |
| SW4 | `sw4` | depth (km), finest spacing (m), two depths where the spacing doubles (3 and 25 km at the start) | `.sfile` |
| Profiles at sites | `borehole` | depth (m), Z spacing (m), the uploaded sites | `.csv` |

- **Area.** For the first three purposes the box is set as now: centre, extent
  X and Y (km) and rotation, by typing or by dragging on the map. The outline
  that stays on the map is the model's footprint as the engine reports it
  (`VelocityModel.geometry`), which `preview` returns. Today's rectangle comes
  from flat-earth arithmetic in the page, and is up to 0.5 km off for a 90 km
  box and several km off for a 300 km box. The page may show its own rectangle
  while a user drags, until the answer arrives. For profiles there is no box.
  The sites come from the upload panel, which keeps its file formats.
- **Model.** "Basins" (on at the start): off means tomography only, and the
  map then shows no outlines. "Minimum Vs" in m/s, 500 at the start.
- **Steps.** Three switches, all on at the start: near-surface taper (`ely`),
  offshore profile (`offshore`), depth averaging (`backus`). With SW4 there is
  a fourth, on at the start: Vs of at least 1600 m/s below the first doubling
  depth, the team's SW4 setting. The `clamp` layer is always there, and
  `coastline` is added when a step needs it.
- **What the model will be.** Each grid's dimensions, the number of points, the
  size of the model before it is zipped, and a rough time. These come from the
  server.
- **Buttons**, as now: copy the config, download the config, generate and
  download.
- **Units.** Extents and depths in km, as now. Spacings in metres and Vs in
  m/s, because the engine's config and its output use them. Today's form has
  spacings in km and Vs in km/s.
- The fields "Model Version", "Topo Type" and "Output Directory" go.
- The page shows the engine's version and the data's release tag.
- A short note on the page says that the engine has changed, that values are
  now in m/s in a new file layout, and where the layout is described.

What each purpose starts with. The area is 200 x 200 km at the centre that the
page uses today.

| Purpose | Starts with | Points | Size |
| --- | --- | --- | --- |
| General grid | depth 30 km, X-Y and Z spacing 400 m | 19 million | about 730 MB |
| EMOD3D | depth 30 km, spacing 400 m | 19 million | about 230 MB |
| SW4 | depth 30 km, finest spacing 200 m, doubling at 3 and 25 km (the team's 0.5 Hz grid) | about 42 million | about 1.2 GB |
| Profiles at sites | depth 1,000 m, Z spacing 10 m | 101 per site | small |

Today's start, 300 x 300 x 45 km at 400 m, would be 2.6 GB as HDF5, over the
limit below.

Example, general grid:

```
Purpose   (•) General grid   ( ) EMOD3D   ( ) SW4   ( ) Profiles at sites
Area      Origin lat -43.53  lon 172.63   Extent X 90 km  Y 90 km   Rotation 0°
Grid      Depth 20 km    X-Y spacing 400 m    Z spacing 400 m
Model     [x] Basins     Minimum Vs 500 m/s
Steps     [x] Near-surface taper   [x] Offshore profile   [x] Depth averaging
Output    (•) HDF5   ( ) Zarr

Grid 226 x 226 x 51 = 2.6 million points. Model size about 104 MB. About 15 s.
[Copy config]  [Download config]  [Generate model & download]
```

### What the server accepts

One JSON object: `purpose`, the fields of that purpose, `basins`, `min_vs`, the
step switches and the output format. Unknown keys are refused. Each value has a
type and a range. From it the server builds the engine's config:

- **Grid.** From the purpose's fields. The surface is the release's DEM. For
  EMOD3D, `nx`, `ny` and `nz` are the extents and depth divided by the spacing.
  For SW4, the refinements are the finest spacing down to the first doubling
  depth, twice that to the second, four times that below, cut off at the
  model's depth, and no decay (SW4 with topography).
- **Layers.** In the order of the team's defaults, each present only if its
  switch is on. `min_vs` replaces the minimum of the Vs clamp. The 1600 m/s
  floor is present only for SW4 with its switch on, at the first doubling
  depth. "Basins" off makes `model_globs` name the tomography only.
- **Paths.** Always the release's own, under `/nzcvm`. No path, glob or layer
  type comes from the request.
- **Checks beyond the engine's own.** The model's footprint, or every site,
  lies inside the tomography's extent, and its deepest cell ends above the
  tomography's bottom (750 km), below which the engine has nothing. The model's size is at most 2 GB before
  zipping. At most 2,000 sites. A refused request gets status 400 and a
  sentence that the page shows beside the field.

The standard settings are a file in the app, copied from `ucgmsim/workflow`,
with the commit it was copied from written at its top. A script compares the
file with a named commit of `workflow` and prints the differences, so that an
update of the defaults is a deliberate change with a diff.

### Addresses

| Address | Answer |
| --- | --- |
| `GET api/settings` | The defaults, the limits, the tomography's extent, the engine's version, the data's tag |
| `GET api/outlines` | The basins' outlines as GeoJSON, in WGS84 |
| `POST api/preview` | For a request: each grid's dimensions, the points, the size, the rough time, the footprint in WGS84, and the config as TOML. 400 if the request would be refused |
| `POST api/runs` | Starts a run: 202 and its id. 400 as for `preview`. 503 if ten runs are already waiting |
| `GET api/runs/<id>` | The run's state, as now |
| `GET api/runs/<id>/download` | The zip, as now |

The new addresses share the prefix `api/`, because nginx sends requests to the
backend by their first path segment.

`POST run-nzcvm` and `POST run-nzcvm/start` answer 410 with "This page is out of
date. Reload it." A page that was open during the update shows that message.
`model-versions/list` and `geojson/` go.

The page takes its defaults and limits from `settings`, and its grid, size and
config text from `preview`, which it asks again shortly after a field changes.
`js/utils.js` loses its grid arithmetic, and the page no longer writes configs.

The config that the page offers, and that goes into the zip, is the one the
server runs, with the paths written relative to a data folder
(`./resources/dem.zarr`, `./models`) as in the engine's README, and a comment at
the top with the engine's version and the data's tag. It runs unchanged with
`nzcvm generate` in a folder that holds that release's data.

### Runs

- `run_model.py` runs `nzcvm generate CONFIG OUTPUT --n-threads 8`. The run
  fails if the engine's exit status is not 0, if the output is missing, or if
  its dimensions differ from the preview's.
- At most two runs at once, as now. At most ten wait, and they start in the
  order in which they arrived.
- The time limit falls from two hours to 30 minutes.
- The zip holds the output and `nzcvm.toml`. A Zarr store and the EMOD3D files
  are zipped as folders.
- Finished models are kept for 2 hours, not 24. A model can be generated again
  in seconds, and the new drive is shared with other apps.
- `scratch/` holds at most 50 GB. Before a run starts, the oldest finished
  models are removed until the new one fits, with its zip. If it still does
  not fit, the request gets 503 and "The site is busy. Try again in a few
  minutes."

### The hardening, in full

The earlier design planned a release 3 for hardening. This release carries all
of it, and nothing else is planned under that name:

- the server builds the config from checked values (above);
- the limits on a model's size, on sites, on waiting runs, on run time and on
  `scratch/` (above), and runs start in the order of their arrival;
- the old request addresses go;
- CORS goes (below).

### Outlines

When the backend starts, it reads each basin mesh's outline, turns it to WGS84,
simplifies it so that the whole file stays under 1 MB, and writes one GeoJSON
file with the mesh's name on each feature. `generate_model_outlines.py` and
`model_versions.py` are deleted.

### Image, data and release

- **Backend image.** `python:3.13-slim-bookworm` by digest. Flask, gunicorn and
  `nzcvm` at the newest release on the day the image is built, with
  `zfpy!=1.0.1.post0`, in a hash-locked list, wheels only.
  `velocity-modelling`, `qcore-utils` and `flask-cors` go.
- **Data.** `fetch-data.sh` downloads `models-<tag>.zip` and
  `resources-<tag>.zip` of the same release as the engine, checks them against
  their `.sha256`, and unpacks them into `data/nzcvm-<tag>/` on the new drive.
  A manifest with the checksum of every unpacked file goes into the release
  folder, as `data.sha256` does now. The folder is mounted read-only at
  `/nzcvm`.
- **Release scripts.** `install-public.sh`, `rollback-public.sh`,
  `container-service.sh` and `compose.yml` keep their logic. They change where
  they name the old engine: the address that shows a site is up
  (`model-versions/list`, in the health check, the trial, the installer's last
  check and the rollback's), the file that shows the data is there
  (`nzcvm_registry.yaml`), and the mount (`/app/nzcvm_data`). Each release's
  `deployment.env` now names its own check address and its data's marker
  file, and a release folder without them, which is release 2, counts as
  having release 2's. So the rollback to release 2 still checks
  `model-versions/list`, and a later release's rollback to this one checks
  `settings`. The trial also checks that `settings` reports the pinned engine
  version and data tag. The rollback returns to release 2, whose images and
  data stay on Mantle. Andrew reads the changed scripts before he runs them.
- **Room on the system disk.** Before the new images are loaded, a reviewed
  step that Andrew runs removes the two stopped `-pre-move` containers and the
  images of release 1 from the app's Docker store. After it, release 2 can no
  longer be rolled back to release 1.
- **A newer engine later** is a release like any other: change the pin, fetch
  that release's data, build, preview, install.

### Tidying that comes along

- CORS is removed. The page and the API have the same origin.
- The old `nzcvm_webapp.service` at the top of the repo and the old server
  instructions in `readme.md` are removed. `2p_nginx_config.conf` stays.
- `readme.md` describes the purposes, the output and local development.
  `docker-compose.yml` stays for local development.
- CI runs the tests on pull requests, with Python 3.13. The deptry check moves
  to Python 3.13.

### How it is checked

- **Unit tests** for the request checks and the config that is built from each
  purpose, with every limit and every refusal.
- **Tests with the real engine on its synthetic data** (`nzcvm synthetic`
  writes a small DEM, Vs30, coastline and models in seconds): each purpose
  generates, the output has the previewed dimensions, and the downloaded config
  reproduces the same output.
- **The box.** For a rotated box, the outermost nodes of the generated grid lie
  within one cell of the footprint that `preview` returned, and the page draws
  that footprint.
- **The defaults.** The app's default config for the SW4 purpose has the same
  layers, with the same values, as the copied section of `workflow`.
- **Page tests** in Chrome, with a stand-in server and with the real one.
- **Preview on real containers with the real data**, as for release 2: every
  purpose and format; one model equal to what the engine writes outside the
  image from the same config; a model of 2 GB over a slow connection; two runs
  at once with others waiting; a killed engine; an old page's request.
- **Rehearsal of the update** from a copy of release 2's installed folder, with
  the installer and the rollback.
- **After the install**, through the public address: `settings`, one model per
  purpose, a large model, the page in Chrome. On Mantle: nothing on the old
  drive, the RAID's error count unchanged. The page's time estimate is compared
  with Mantle's real times and corrected if it is off.

## Calls made by Claude, for Andrew to check

- The four purposes, with the general grid selected at the start. Andrew agreed
  on 18 December 2026.
- The limit is the model's size, 2 GB before zipping, not its run time. Andrew
  agreed on 18 December 2026.
- The old versions and the old addresses go completely. Andrew agreed on 18
  December 2026.
- The defaults are the team's SW4 workflow defaults, for every purpose, except
  the 1600 m/s floor, which is offered only with SW4. Jake should confirm that
  this suits EMOD3D and general grids, in particular Qs = 0.05 Vs, Qp = 2 Qs
  and `depth_t` 350.
- The 1600 m/s floor keeps its value whatever the finest spacing is, and moves
  with the first doubling depth. Jake should confirm.
- A box or a site outside the tomography's extent is refused, although the
  engine would fill it from the offshore profile.
- The outline on the map is the engine's footprint, not the page's own
  rectangle.
- What each purpose starts with, in particular 200 x 200 x 30 km in place of
  300 x 300 x 45 km, and the team's 0.5 Hz grid for SW4.
- Finished models are kept for 2 hours, and `scratch/` holds at most 50 GB.
  The new drive has 7.7 TB free.
- The release scripts change in the places named above, so Andrew reads them
  again before running them with sudo.
- The branch is not pushed until the release is live, as with release 2. Until
  then the tests and the linter run on the workstation, not in GitHub's CI.
- Spacings in metres and Vs in m/s on the form.
- HDF5 for the general grid at the start, because one file is easier to handle
  than a Zarr folder. Zarr is about half the size.
- EMOD3D topography: tapered at the start, as SQUASHED_TAPERED was.
- Eight threads for a run, two runs at once, ten waiting, 30 minutes, 2,000
  sites. Mantle has 32 cores and 62 GB of memory.
- The engine is pinned at the newest release on the day of the build, not at
  v2026.12.5, which was only the newest on the day of the trial.
- Release 1's images are removed before this release is installed.
- The page carries a note about the change. No one is told in any other way;
  Andrew may want to tell his group. (Release 20261221 took the note off the
  page on 19 December 2026, at Andrew's request: it would soon have read as out
  of date. The message after a download still links to the engine's
  description of its output.)

## Left to the builder

- The names of the JSON keys, and the exact ranges, provided every request
  that the page can make under the limits is accepted.
- How the size is estimated for each format, provided the estimate is never
  more than 10% below the real size.
- The constants of the rough time, from measurements.
- How the outlines are simplified.
- How the tomography's extent is taken from `ep2020.zarr`.
- The layout of the form and how the fields change with the purpose, provided
  the page tests cover every purpose.
- The file layout of the backend's new modules.
- How local development gets its data: the synthetic data, or a fetched
  release.
- Branch and pull-request structure.
