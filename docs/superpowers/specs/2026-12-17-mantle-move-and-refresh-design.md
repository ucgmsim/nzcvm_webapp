# NZCVM web app: move to Mantle's new drive, refresh the engine and models, harden

Design, 17 December 2026. Status: approved by Andrew on 17 December 2026,
together with the plan for release 1.

Release 1 was installed by Andrew on 17 December 2026 at 20:13 NZDT, as release
20261218. Checked afterwards: the service is active, no process of the app has
the old drive mounted, the public site is equal to the copy saved before the
move, and a small model is bit-identical to the reference. To go back:
`sudo bash /mnt/new_data/web_apps/nzcvm_webapp/releases/20261218/rollback-public.sh`.

Release 2 was installed by Andrew on 18 December 2026 at 07:18 NZDT, as release
20261219. Checked afterwards through the public address: the nine versions are
listed with 2.09 selected, every file of the page is equal to the reviewed
image, a small model is bit-identical to the one from the preview, and a model
of 2.5 million points, which release 1 could not deliver, arrived after 161 s.
The page had estimated 137 s. On Mantle, no process of the app has the old
drive mounted. Andrew then generated a larger model with the page's button. To
go back to release 1:
`sudo bash /mnt/new_data/web_apps/nzcvm_webapp/releases/20261219/rollback-public.sh`.

Release 3 has not been started.

## Why

The public NZCVM web app (<https://quakecoresoft.canterbury.ac.nz/nzcvm_webapp/>)
runs on Mantle from `/mnt/mantle_data`, a RAID whose drive `sdb` is silently
corrupting stored data. The app must move to the healthy drive, to a new
shared home for web apps at `/mnt/new_data/web_apps`. While it is being
handled, it should also catch up with the current velocity-model engine, data
and model versions, and have its fragile parts fixed.

The app is used by the researchers in Andrew's group. Their only feedback is
that it is good; they are not asking for new features.

## Goals

1. The app runs entirely from `/mnt/new_data/web_apps/nzcvm_webapp` and never
   reads or writes `/mnt/mantle_data`.
2. It starts reliably after a reboot, without pulling code, data or images
   from the internet at start.
3. Each release is pinned (image IDs, data commit), installed by a reviewed
   script that Andrew runs with sudo, and can be rolled back, following the
   pattern of `nzgd_map` (`~/src/nzgd_map/docker/mantle/`).
4. The site offers every model version in `velocity_modelling` main that can be
   generated with the current engine and data. On 17 December 2026 that is all
   but 3.01 EP2025 (see release 2).
5. Known faults are fixed.

## Non-goals

- New features or a changed look. Apart from the longer model list, the
  corrected Min Vs label and downloads that `unzip` can open, a user should
  notice no difference.
- User accounts, or a list of past models. (Changing how a model is requested
  was a non-goal until 17 December 2026, when Andrew approved the fix for long
  runs in release 2.)
- Changing the reverse proxy on 2p (`ucquakecore2p`). The app keeps Mantle
  port 8888, so 2p's configuration stays as it is.
- Moving rootless Docker's own storage off the system disk.
- `nzgmdb_app`, `seismicnow` or any other service on Mantle.
- Model versions that are only on unmerged branches (for example
  `3p01_SW2025` on `velocity_modelling`'s `3p01` branch).

## Anti-goals

- Any command, script or service start that touches a path under
  `/mnt/mantle_data`. This includes `ls`, `du`, `git status`, reading the old
  compose file, and deleting the old deployment. The old files stay where
  they are, untouched.
- Starting the existing `nzcvm_webapp.service` unit. Its start runs
  `git pull` and `git lfs pull` on the RAID.
- Running anything with sudo on Mantle other than by Andrew, by hand.
- A release whose contents can change after it was tested (`latest` tags,
  unpinned installs from a git branch, pulls at service start).

## Current state (checked 17 December 2026)

**Mantle**

- `/mnt/mantle_data`: ext4 on RAID5 `md127`, mounted `rw,relatime`; failing.
- `/mnt/new_data`: ZFS pool `tank` (zfs 2.2.2), one 9.1 TB disk, 7.7 TB free,
  `root:users` mode 2775. `arr65` is not in `users`, so creating anything at
  its top level needs sudo. `/mnt/new_data/web_apps` does not exist.
- `/` (NVMe): 98 GB, 4.8 GB free. Rootless Docker for the `nzcvm_webapp`
  account keeps its images and containers in
  `/home/nzcvm_webapp/.local/share/docker`, on this disk, not on the RAID
  (confirmed from the running containers' mount tables in `/proc`). How much
  it holds is unknown: `arr65` cannot read that directory.
- Account `nzcvm_webapp`: uid 1009, gid 1010, linger on, rootless Docker
  socket `unix:///run/user/1009/docker.sock`.
- `arr65` has no passwordless sudo.
- `git`, `git-lfs` 3.4.1, `rsync`, Docker 28.1.1 with the compose plugin are
  installed.
- `mnt-new_data.mount` exists only once ZFS has mounted the pool (its source
  is `/proc/self/mountinfo`, there is no generated unit file), so
  `RequiresMountsFor=` alone does not hold a service back at boot.

**The deployment**

- `/mnt/mantle_data/nzcvm_webapp/src/nzcvm_webapp`: checkout of this repo at
  `994d258`. Only its `docker-compose.yml` is used.
- `/mnt/mantle_data/nzcvm_webapp/src/nzcvm_data`: clone of
  `ucgmsim/nzcvm_data` at `f8fc1c9` (7 November 2025), bind-mounted
  read-write into the backend at `/app/nzcvm_data`. Nothing in the app or
  the engine writes into it.
- Two containers, started by compose with `restart: always`:
  `nzcvm_webapp_frontend` (nginx, static files, publishes `8888:80`) and
  `nzcvm_webapp_backend` (gunicorn on 5000, two sync workers). nginx reaches
  the backend by the name `nzcvm_webapp_backend`.
- Images `earthquakesuc/nzcvm_webapp_backend:latest` and
  `earthquakesuc/nzcvm_webapp_frontend:latest`, both pushed to Docker Hub on
  7 November 2025. Their config digests on Docker Hub are
  `sha256:0f3c9f872a8f4e82440c05830409517b79c76006839bd6f68d486119333e6b0c`
  (backend) and
  `sha256:9d9d546d6b0b0d072d35a9ebf14809e99e024f358020b8684128dea68ffa3df9`
  (frontend). On Mantle's Docker these should be the image IDs of the running
  containers; the installer must confirm that, not assume it.
- `/etc/systemd/system/nzcvm_webapp.service` is enabled but has been in the
  failed state since the boot of 30 March 2026: it ran before the RAID was
  mounted. The containers are up only because of `restart: always`. Because
  the unit is not active, `systemctl stop` does not stop the containers.
- None of this app's files are in the damage investigation's tables
  (`/mnt/new_data/mantle_listing/mantle_data-2026-12-14/damaged-entries.tsv`).
- Nothing on the RAID is unique to this app: the code and data are on GitHub
  and the images are on Docker Hub and in the account's Docker store.

**The models**

- The live site lists 2.02, 2.03, 2.07, 2.08 and 2.09.
- `velocity_modelling` main (PyPI `velocity-modelling` 2026.10.2) has
  `2p02`, `2p03`, `2p06`, `2p07`, `2p08`, `2p09`, `2p09_no_basin`,
  `3p01_EP2010`, `3p01_EP2020`, `3p01_EP2025`. The release is the same
  commit as main (`c293443`), a pure-Python wheel that contains all ten
  model version files. Since the image was built the engine has had
  corrections to grid sampling (August 2026), the Ely taper and the GTL
  (December 2025).
- 2.06 and the 3.01 versions are missing from the live site only because
  they were added to `velocity_modelling` after the image was built
  (26 November and 18 December 2025).
- `3p01_EP2020` has the same definition as `2p09`: the same tomography and
  the same basins.
- `nzcvm_data` main is at `c547c43`, 25 commits past the deployed commit,
  including registry path fixes and a Dunedin boundary fix.
- The backend lists a version only if a basin outline file was generated for
  it, and outline generation fails for a version with no basins, so
  `2p09_no_basin` is hidden today.
- A trial run of the existing outline generator on the ten version files
  with current `nzcvm_data` produced outlines for all nine versions that
  have basins, with no warnings; only `2p09_no_basin` failed, as expected.

**Trials on the workstation (17 December 2026)**

- The two Docker Hub images, pulled by digest, have exactly the image IDs
  given above. The backend image contains `velocity_modelling` at `9871c2c`.
- Compose v2.35.1 (Mantle's version) and v5.5.0 both run images given by bare
  ID, refuse a missing image or data folder, stop both containers when one
  dies, and stop cleanly on SIGTERM.
- With the data at `f8fc1c9` mounted read-only, the containers were healthy
  8 seconds after starting, listed the live site's five versions, and
  generated a 2.09 model.
- The app's zip files use LZMA, which Linux's `unzip` cannot extract; Python
  can. Release 2 changes this, at Andrew's request.

**The workstation**

- `arr65` reaches a rootless Docker daemon (29.7.2, `overlay2`) without
  sudo; `docker info` works as is. Compose v5.5.0 is installed.

**Faults found in the app**

- The backend image installs `velocity_modelling` from git main at build
  time, on Alpine, compiling llvmlite and numba from source.
- `app.py` and `startup.sh` hard-code
  `/usr/local/lib/python3.12/site-packages/velocity_modelling`.
- `logger.info("Received config data:", config_data)` is a malformed logging
  call.
- "Min Vs (m/s)" takes km/s (default 0.5).
- Display names are title-cased: `3p01_EP2025` would show as "3.01 Ep2025".
- `leaflet` and `leaflet-auto-graticule` are imported from esm.sh without a
  version.
- The repo has no tests. CI runs ruff and deptry only.

## Approaches

**How the app is packaged**

1. *Keep the two images and compose, pinned by image ID, in release folders.*
   Chosen. It is the least change to an app that works, and the same scripts
   serve the like-for-like move (which must use the existing two images) and
   every later release.
2. *Merge into one image, as `nzgd_map` is.* The `nzgd_map` scripts would
   carry over almost unchanged, but it means rebuilding the image's structure
   for no benefit to users, and the like-for-like move would still need
   separate handling for the two existing images.

**How images reach Mantle**

1. *Tested image exported as a tarball, staged with checksums, loaded by the
   installer.* Chosen, as in `nzgd_map`. The bytes installed are the bytes
   tested, with no registry or login needed on the server.
2. *Push to Docker Hub and pull by digest.* Also pinned, but adds a public
   publishing step and a dependency on Docker Hub during installation.

**Order**

1. *Three releases: move, refresh, harden.* Chosen, and agreed with Andrew.
   The move changes nothing but the location, so it can happen quickly and a
   fault afterwards has one possible cause. The first release on the new
   drive then becomes the rollback target for the refresh, so rolling back
   never returns to the RAID.
2. *One hop: build the refreshed app and install it straight onto the new
   drive.* One outage instead of three, but the app stays on the RAID until
   all the rebuild work is done, and a rollback would go back to the RAID.

## Design

### Layout on the new drive

```
/mnt/new_data/web_apps/                        root:root 755, plain directory
└── nzcvm_webapp/                              root:root 755
    ├── staging/                               arr65:arr65 700, bundles awaiting install
    ├── releases/<YYYYMMDD>/                   root:root, files 644, scripts 755
    │   ├── compose.yml
    │   ├── deployment.env
    │   ├── nzcvm_webapp.service
    │   ├── previous-nzcvm_webapp.service
    │   ├── container-service.sh
    │   ├── install-public.sh
    │   ├── rollback-public.sh
    │   └── SHA256SUMS
    ├── data/nzcvm_data-<commit>/              root:root, world-readable, never modified
    └── scratch/                               nzcvm_webapp:nzcvm_webapp 700 (release 2)
```

`web_apps` is a plain directory like everything else on that drive, not a
separate ZFS dataset. Other apps get their own folder beside `nzcvm_webapp`.
It was made on 17 December 2026 with `nzgd_map`, which has the same layout. Its
`README.txt` allows one folder per app, so `staging` is inside this app's
folder, and each app has an entry in that file.

The source for the scripts lives in this repo under `deploy/mantle/`, with
each release's `deployment.env` and unit under `deploy/mantle/releases/<id>/`,
as in `nzgd_map`.

### Release scripts

Modelled on `nzgd_map`'s, adapted to two containers run by compose.

- `deployment.env`: release ID, both image IDs, the data folder name, the
  expected model list, and the previous release's ID and image IDs. No
  secrets; this app has none.
- `data.sha256`: the SHA-256 of every file in the data folder. `SHA256SUMS`
  covers it like every other file in the bundle.
- `compose.yml`: both services with images given by pinned ID and never
  pulled, the data folder mounted read-only at `/app/nzcvm_data`, `8888:80`
  published, container names `nzcvm_webapp_backend` and
  `nzcvm_webapp_frontend` (nginx depends on the backend's name), a label
  marking the containers as this service's, the `local` log driver with a
  size cap, and a health check on the frontend that requests
  `model-versions/list` through nginx, so it proves nginx, the backend and
  the model list together.
- `container-service.sh {prepare|run|healthy|stop|cleanup|trial}`: called by the
  unit. `prepare` waits for rootless Docker, checks that `/mnt/new_data` is a
  mount point and the data folder is readable, checks both image IDs exist,
  and removes leftover containers that carry this service's label. `run`
  runs compose in the foreground. `healthy` waits for the health check.
- `nzcvm_webapp.service`: `Type=exec`, `User=nzcvm_webapp`, ordered after
  `user@1009.service`, `network-online.target` and `zfs-mount.service`, with
  `RequiresMountsFor=` the app folder, `Restart=always`, `RestartSec=15` and
  `StartLimitIntervalSec=0`. Together with `prepare`'s mount check, a start
  that comes too early at boot fails and is retried until the drive is there.
- `install-public.sh [--check]`: run with sudo on Mantle from a
  staging folder. It verifies `SHA256SUMS`, the account's uid and gid, the
  mount, free space on the system disk (at least 3 GiB before loading an
  image), the data manifest and the image IDs; installs the release folder
  and, if absent, the data folder; saves the current unit as
  `previous-nzcvm_webapp.service`; installs the new unit, starts it, and
  requires both containers to be running the pinned images and healthy. If
  startup fails it restores what was there before. `--check` runs every
  verification and changes nothing; Andrew runs it first.
- `rollback-public.sh`: restores the previous unit and restarts the previous
  release, verifying it is healthy.
- Tests drive the scripts with stand-in `docker`, `systemctl` and similar
  commands, as `nzgd_map`'s tests do. They need neither Docker nor sudo.

None of the scripts refer to `/mnt/mantle_data`.

### Release 1: move, like for like

Same two images, same data commit (`f8fc1c9`), new location.

1. Andrew creates the folders once:
   `sudo install -d -o root -g root -m 755 /mnt/new_data/web_apps/nzcvm_webapp` and
   `sudo install -d -o arr65 -g arr65 -m 700 /mnt/new_data/web_apps/nzcvm_webapp/staging`.
2. A fresh copy of `nzcvm_data` at `f8fc1c9`, including its LFS files and
   without `.git`, is placed in staging as `arr65` (no sudo). It is checked
   against a manifest of SHA-256 sums made from a separate fresh clone on the
   workstation, so two independent downloads must agree. It is never copied
   from the RAID.
3. The release bundle (scripts, compose file, env, unit, `SHA256SUMS`) is
   copied to staging. There is no image tarball: the images are already in
   the account's Docker store, on the system disk. The bundle pins the two
   Docker Hub config digests given above. `--check` prints the image IDs of
   the running containers and Docker's disk use; if the IDs differ from the
   pinned ones, the bundle is cut again with the IDs that are running,
   because like for like means what is running now.
4. The reference for the model check is a small model generated on the
   workstation with the same two images and a fresh copy of the same data.
   It is not generated on the live site, because that makes the old backend
   read the RAID. A trial gave bit-identical results with and without the
   workstation CPU's newer instructions, so Mantle's result should match.
   The live page, model list and outlines are saved over HTTP before the
   move; the old containers serve those from inside the image, not from the
   RAID.
5. Andrew runs `install-public.sh --check`, then `install-public.sh`. Before
   it stops anything, the installer starts the new release beside the old one
   on `127.0.0.1:18888`, waits until it is healthy, checks its model list and
   removes it again. It also refuses to switch while someone's model is being
   generated. For this first release it then takes over from the old
   deployment:
   it confirms the two running containers use the expected image IDs, stops
   them with `docker stop`, sets their restart policy to `no` and renames
   them with a `-pre-move` suffix. They are kept, stopped, as the way back.
   It does not run the old unit, read the old compose file, or touch the
   RAID.
6. Checks after the move: the unit is active; both containers are healthy;
   no mount of either container is under `/mnt/mantle_data`; the public page
   loads, lists the same five versions and draws the outlines, all equal to
   what was saved before the move; the same small model is generated and its
   HDF5 datasets match the reference.
7. Rollback for this release only: stop the new service, rename the kept
   containers back, set their restart policy to `always` and `docker start`
   them, and restore the old unit file without starting it. That returns to
   exactly today's state, including its dependence on the RAID.

Expected outage: about a minute.

### Release 2: current engine, data and models

- **Backend image.** `python:3.12-slim-bookworm`, with
  `velocity-modelling==2026.10.2` from PyPI and every dependency locked with
  hashes. `qcore-utils[cli]` is listed too: the engine needs it but does not ask
  for it. No Alpine source builds. The app finds `velocity_modelling`'s
  `model_versions` folder from the installed package, not a hard-coded path,
  and writes generated outlines to its own folder, not into `site-packages`.
- **Frontend image.** As now, with the CDN imports pinned to
  `leaflet@1.9.4` and `leaflet-auto-graticule@2.0.0?deps=leaflet@1.9.4`.
- **Data.** `nzcvm_data` at `c547c43`, installed beside the old data folder
  as `data/nzcvm_data-c547c43/` by the same two-clone check.
- **Where images are built.** Builds, timing runs, the preview checks and
  the export all use the workstation's rootless Docker, the daemon
  `docker info` reaches as `arr65`, so the image exported is the one tested.
  Unlike `nzgd_map`'s scripts, these do not use `/var/run/docker.sock` or
  sudo.
- **Model list.** Nine versions, in this order: "3.01 EP2020", "3.01 EP2010",
  "2.09", "2.09 no basin", "2.08", "2.07", "2.06", "2.03", "2.02". The page
  starts with 2.09 selected, as now. They are taken from the installed package,
  not from a list kept in this repo; names keep the descriptor's capitals.
  - *3.01 EP2025 is left out for now*, as Andrew decided on 17 December 2026. Its
    tomography is missing from the registry in `nzcvm_data` main since commit
    `c69d838`, so the engine cannot generate it. Putting the entry back is not
    enough: the data file on main does not match it and fails that repository's
    tests. A newer file on the unmerged branch `NZVM3p01` passes them. A version
    whose tomography the data does not have is not listed, and the reason is
    logged. EP2025 can be added in a later release, once its data is on main.
  - A version whose definition has no basins is listed and shows no outlines.
  - The preview requires exactly the nine names. Any other version that cannot
    be produced stops release 2 and goes to Andrew; none is dropped quietly.
- **Min Vs label** corrected to km/s. The "Upload Locations" panel stays: an
  earlier version of this design took `locationUpload.js` for dead code, but it
  builds its own panel and works (checked on the live page, 17 December 2026).
- **Long runs.** Cloudflare, in front of the public address, gives up on a
  request that has no answer after about two minutes, so a model that takes
  longer never reaches the user (seen on 17 December 2026: HTTP 524 after 125 s
  for a model that took 218 s). The page therefore starts a run, asks every few
  seconds whether it is ready, and then downloads it. To the user it looks as
  before: the same button, countdown and download.
  - `POST run-nzcvm` answers at once with a run's ID. `GET run-nzcvm/<id>` gives
    its state: queued, running, done or failed. `GET run-nzcvm/<id>/download`
    gives the zip.
  - At most two models are generated at once, as now. A third waits, and the
    page says so.
  - A run is stopped after two hours. The page still refuses a model that it
    estimates at an hour or more.
  - A finished model is kept for 24 hours and then removed. Runs do not survive
    a restart of the service; the page then asks the user to start again.
  - Anyone who calls `run-nzcvm` from a script and expects a zip in the answer
    must change the script.
- **Scratch folder.** Runs are kept in `scratch/` on the new drive, mounted into
  the backend. It is emptied when the service starts. Downloads are streamed
  from there, however slow the connection.
- **Zip format.** The download is compressed with Deflate, not LZMA, so that
  Linux's `unzip` and other common tools can open it. Andrew asked for this on
  17 December 2026. The preview checks that `unzip` extracts a download and
  compares its size and the time taken with LZMA's.
- **Run-time estimate.** The same 2.09 grid is timed in the old and new
  images on the workstation, and the estimate's per-point constant is scaled
  by the ratio. Mantle's own speed cancels out, so no timing run on Mantle is
  needed before release. There stays one constant for all versions, as now.
  The preview times every version on the same grid; if any is slower per
  point than 2.09, the constant is set from the slowest, so the estimate and
  the one-hour limit err on the safe side. Measured on 17 December 2026 with
  2.5 million points: 2.09 took 139 s in the old image and 110 s in the new one,
  and no version was slower, so 6.1e-5 becomes 4.9e-5. The page's default grid,
  which was just over the limit, is then accepted.
- **Checks before export**, by a preview script on the workstation that
  builds both images, runs them with the pinned data and tests over HTTP:
  the page and its scripts load; the model list is exactly the nine names in
  order; every outline file loads (empty for the no-basin version); a small
  model is generated for every version and each zip holds a readable HDF5
  with the expected grid shape; and for one version the result equals what
  `velocity-modelling` 2026.10.2 produces from the same config when run
  directly.
- **Release.** Both images are exported as tarballs, staged with checksums,
  and installed with `install-public.sh`, which from now on only replaces one
  release with the next: the version that took over from the old deployment
  stays in release 1's folder. Rollback returns to release 1 on the new drive.
- Once release 2 has been confirmed in use, a separate reviewed step removes
  the kept `-pre-move` containers and the two old images from the account's
  Docker store, to recover space on the system disk.

Results from release 2 will differ from release 1 for the same request,
because of the engine corrections. That is intended.

### Release 3: hardening

No change a user would notice in normal use. This repository is public, so the
details are kept out of it until the release is installed.

The release also adds tests of the backend to CI, and removes the old
root-level `nzcvm_webapp.service` and the server instructions that refer to
`/mnt/mantle_data` from the readme. `docker-compose.yml` stays for local
development. `2p_nginx_config.conf` stays as the record of 2p's configuration.

## Calls made by Claude, for Andrew to check

- Two containers with compose are kept; the app is not merged into one image.
- Images are delivered as tested tarballs. Docker Hub is no longer part of
  deployment; the images already there are left as they are.
- `web_apps` is a plain root-owned directory. This app's folder has a `staging`
  folder owned by `arr65`, so that bundles can be copied there without sudo.
- Claude copies bundles and data into `staging` over ssh as `arr65`. Every
  sudo command is run by Andrew.
- Data is a fixed, read-only copy per `nzcvm_data` commit. The service no
  longer pulls code, data or images when it starts, so an update is always a
  deliberate release.
- The old containers are kept, stopped, until release 2 is confirmed. Nothing
  on the RAID is modified or deleted by this work, then or later.
- If the running images turn out not to match Docker Hub's, release 1 pins
  what is running.
- Images are built and tested with the workstation's rootless Docker, by
  Claude, without sudo.
- One run-time constant for all versions, set from the slowest.
- A version that cannot be produced correctly stops release 2; it is not
  dropped.
- The list order is as given above. The default stays 2.09 until 3.01 EP2025
  can be offered, as Andrew decided on 17 December 2026.
- Left out on purpose: moving Docker's storage off the system disk, and the
  unmerged model versions.

## Left to the builder

- The compose project and network naming, provided the kept `-pre-move`
  containers and their network cannot collide with the new ones.
- Branch and pull-request structure: one branch per release is suggested.
