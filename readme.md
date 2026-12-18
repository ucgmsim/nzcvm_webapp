## Introduction

The New Zealand Community Velocity Model (NZCVM) web app generates models of the
velocity of seismic waves under New Zealand, for an area that a user picks on a
map. It is at <https://quakecoresoft.canterbury.ac.nz/nzcvm_webapp/>.

The models come from the [`nzcvm`](https://github.com/ucgmsim/nzcvm) engine: the
EP2020 tomography with the basin and near-surface meshes of one of its releases.
The page shows which version of the engine and which release of its data it uses.

## What it generates

The form starts with what the model is for, and shows the settings of that
purpose.

| Purpose | Grid | Output in the zip |
| --- | --- | --- |
| General grid | A box with one spacing across and one in depth, following the topography | `model.h5` (NetCDF4/HDF5), or `model.zarr` |
| EMOD3D | An EMOD3D grid, with tapered or squashed topography | `emod3d/rho3dfile.d`, `vp3dfile.p`, `vs3dfile.s` |
| SW4 | Blocks whose spacing doubles at two depths, for SW4 with topography | `model.sfile` |
| Profiles at sites | A column under each uploaded site | `profiles.csv` |

Velocities are in m/s, densities in kg/m³, and positions in metres in NZTM2000
(EPSG:2193), except in the EMOD3D files, which have EMOD3D's units: km/s and
g/cm³, and no Qp or Qs. The engine's readme describes
[how to read the output](https://github.com/ucgmsim/nzcvm#reading-the-output).

The processing steps and their values are the team's standard settings for the
engine. Every zip also holds `nzcvm.toml`, the configuration that made the model.
It runs as it is in a folder that holds the same release's `models` and
`resources`, and its first lines give the command. To use a setting that the form
does not offer, download the configuration from the page, change it, and run the
engine yourself.

A model can have at most 2 GB before it is zipped, and profiles at most 2,000
sites. Two models are generated at a time and ten more can wait. A finished model
is kept for two hours.

## Asking for a model from a script

| Request | Answer |
| --- | --- |
| `GET api/settings` | The form's start values, the limits, the tomography's extent, the engine's version and the data's release |
| `POST api/preview` with a request as JSON | What the model will be: its grids, points, size, time and footprint, and its configuration |
| `POST api/runs` with the same JSON | `{"id": "..."}`, with the status 202 |
| `GET api/runs/<id>` | `{"state": "queued"}`, `"running"`, `"done"` or `"failed"`; 404 if there is no such run |
| `GET api/runs/<id>/download` | The zip, once the state is `done` |

A request that is refused gets the status 400 with `{"error": ..., "field": ...}`,
and one that meets a busy site gets 503. The request's keys are listed at the top
of [model_request.py](nzcvm_webapp/nzcvm_webapp_backend/model_request.py), and
[check_site.py](tests/live/check_site.py) builds one for each purpose. All runs
end if the service restarts.

## Modifying the web app

Run the app on your own computer with a data folder. A small one, made from
formulas in about 20 seconds, is enough for most changes:

```bash
uv run --no-project --python 3.13 \
    --with-requirements nzcvm_webapp/nzcvm_webapp_backend/requirements.lock \
    bash tests/synthetic_data.sh ~/nzcvm-test-data
NZCVM_DATA_ROOT=~/nzcvm-test-data docker compose up --build
```

Then open <http://localhost:8888>. The test data covers about 100 km around
172.3°E, 43.6°S, so move the box there and make it 30 km or less. For the real
data of a release (1.2 GB), use
[deploy/mantle/fetch-data.sh](deploy/mantle/fetch-data.sh):

```bash
deploy/mantle/fetch-data.sh v2026.12.6 ~/nzcvm-v2026.12.6
NZCVM_DATA_ROOT=~/nzcvm-v2026.12.6 NZCVM_DATA_TAG=v2026.12.6 docker compose up --build
```

Run the tests with

```bash
uv run --no-project --python 3.13 \
    --with-requirements nzcvm_webapp/nzcvm_webapp_backend/requirements.lock \
    --with pytest --with pytest-xdist --with playwright pytest -q -n 8
```

They build the small data folder themselves. The tests of the page need Google
Chrome and an internet connection.

To put a change on Mantle, make a new release as described in
[deploy/mantle/README.md](deploy/mantle/README.md).

### A newer engine

The engine's version is in `requirements.txt`, and its data is the release of
`ucgmsim/nzcvm` with the same number. To change it:

1. Change the version in `requirements.txt` and lock the packages again. The
   command is in
   [requirements-image.in](nzcvm_webapp/nzcvm_webapp_backend/requirements-image.in).
2. Make a release with that version and its data, as the Mantle readme describes.

### The standard settings

[standard_settings.yaml](nzcvm_webapp/nzcvm_webapp_backend/standard_settings.yaml)
is a copy of the team's settings for the engine in `ucgmsim/workflow`. To see what
has changed there since the copy was made:

```bash
uv run --no-project --with pyyaml python tools/compare_standard.py ~/src/workflow
```

To take a change over, copy the section again and write the new commit at the top
of the file. The form's start values are in
[settings.py](nzcvm_webapp/nzcvm_webapp_backend/settings.py).

## Where things are

- [index.html](index.html), [js](js), [css](css): the page
- [nzcvm_webapp/nzcvm_webapp_backend](nzcvm_webapp/nzcvm_webapp_backend): the backend and its image
  - [app.py](nzcvm_webapp/nzcvm_webapp_backend/app.py): the addresses that the page uses
  - [model_request.py](nzcvm_webapp/nzcvm_webapp_backend/model_request.py): checks a request and builds the engine's configuration
  - [preview.py](nzcvm_webapp/nzcvm_webapp_backend/preview.py): what a request's model will be
  - [runs.py](nzcvm_webapp/nzcvm_webapp_backend/runs.py) and [run_model.py](nzcvm_webapp/nzcvm_webapp_backend/run_model.py): generating models in the background
  - [outlines.py](nzcvm_webapp/nzcvm_webapp_backend/outlines.py): the basin outlines on the map
- [nzcvm_webapp/nzcvm_webapp_frontend](nzcvm_webapp/nzcvm_webapp_frontend): the nginx image that serves the page
- [docker-compose.yml](docker-compose.yml): runs both on your own computer
- [deploy/mantle](deploy/mantle): the releases on Mantle
- [tests](tests): the tests, and in [tests/live](tests/live) the checks of a running site
- [2p_nginx_config.conf](2p_nginx_config.conf): the part of 2p's nginx configuration that passes requests on to Mantle
