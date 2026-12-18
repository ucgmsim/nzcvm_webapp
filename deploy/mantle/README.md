# The NZCVM web app on Mantle

The app runs from `/mnt/new_data/web_apps/nzcvm_webapp` as two containers
(nginx and the Flask backend) under the `nzcvm_webapp` account's rootless
Docker. The system service `nzcvm_webapp.service` starts and supervises them.

**Never touch `/mnt/mantle_data`.** That RAID has a drive that returns corrupted
data. Even reading a file there can write to the disk, and a write can destroy
the last good copy of the data next to it. The app ran from there until it was
moved. Its old files stay as they are: do not list, read, update or delete them.

## What is installed

```
/mnt/new_data/web_apps/nzcvm_webapp/
├── releases/<YYYYMMDD>/         one folder per release
├── data/nzcvm-<tag>/            read-only data of the engine: a release of ucgmsim/nzcvm
├── scratch/                     models, while they are generated and for two hours after
└── staging/                     new releases, waiting to be installed
```

A release never changes once it is installed. Its images are named by ID and kept
in its folder, its data is named by the engine's release, and nothing is
downloaded when the service starts. To change anything, make a new release.

`data/nzcvm_data-c547c43` belongs to release 20261219, which had the engine
before this one. It stays for as long as that release may be returned to.

## Files in this folder

| File | Purpose |
| --- | --- |
| `compose.yml` | The two containers |
| `container-service.sh` | What the service runs; also starts a trial beside the live site |
| `install-public.sh` | Checks a release, tries it out, then replaces the running one with it |
| `rollback-public.sh` | Returns to the release that ran before |
| `fetch-data.sh` | Downloads and checks the engine's data of one release of `ucgmsim/nzcvm` |
| `make-bundle.sh` | Gathers a release's files, images and checksums |
| `releases/<YYYYMMDD>/` | What is particular to one release: image IDs, the engine's version, its data's release and checksums, service file |

## Making a release

1. Copy the last folder in `releases/` to one named after the new release, and
   change the release's name in `nzcvm_webapp.service` and `deployment.env`.
   `NZCVM_WEBAPP_PREVIOUS_RELEASE_ID` is the release that runs on Mantle now.

2. In `deployment.env`, the engine's version is the one in `requirements.txt`,
   and the data's tag is the release of `ucgmsim/nzcvm` with that number. If
   they change, change `NZCVM_WEBAPP_ENGINE_VERSION`, `NZCVM_WEBAPP_DATA_TAG` and
   `NZCVM_WEBAPP_DATA_NAME`, fetch the data and list its checksums.

   ```bash
   deploy/mantle/fetch-data.sh TAG ~/nzcvm-TAG
   (cd ~/nzcvm-TAG && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) \
       > deploy/mantle/releases/RELEASE/data.sha256
   ```

   `deployment.env` also names the address that answers when the site is up
   (`NZCVM_WEBAPP_CHECK_PATH`) and a file that is there when the data is
   (`NZCVM_WEBAPP_DATA_MARKER`). The installer and the rollback read them from
   the folder of the release that they start. Release 20261219 has neither line,
   and they take `model-versions/list` and `nzcvm_registry.yaml` for it.

3. Build both images from the repo's root, and write their IDs, from
   `docker image inspect --format '{{.Id}}' IMAGE`, into `deployment.env`.

   ```bash
   docker build -t nzcvm-backend:dev -f nzcvm_webapp/nzcvm_webapp_backend/Dockerfile .
   docker build -t nzcvm-frontend:dev -f nzcvm_webapp/nzcvm_webapp_frontend/Dockerfile .
   ```

4. Run the tests (the main readme has the command), then the preview and the
   rehearsal. Each ends with `PASS` and takes about ten minutes. They use the
   real images and data on your own computer's Docker. If you change the code
   after this, start again from step 3.

   ```bash
   tests/live/preview_release.sh RELEASE ~/nzcvm-TAG
   rsync -a mantle:/mnt/new_data/web_apps/nzcvm_webapp/releases/PREVIOUS /tmp/
   tests/live/rehearse_update.sh /tmp/PREVIOUS PREVIOUS_DATA RELEASE ~/nzcvm-TAG
   ```

   `PREVIOUS_DATA` is the data folder of the release that is installed. If the
   new release has the same data, name the same folder twice. The rehearsal then
   also checks that the update does not change a model.

## Installing a release

Steps 1 and 2 need no sudo. The example installs release 20261220, whose data
was new. A release with the data that is installed already, such as 20261221,
skips step 2 and does not copy `fetch-data.sh`.

1. Copy the release to Mantle.

   ```bash
   deploy/mantle/make-bundle.sh 20261220 /tmp/nzcvm_webapp-20261220
   rsync -a /tmp/nzcvm_webapp-20261220 deploy/mantle/fetch-data.sh \
       mantle:/mnt/new_data/web_apps/nzcvm_webapp/staging/
   ```

2. On Mantle, download the data into the staged release, unless that data is
   installed already.

   ```bash
   cd /mnt/new_data/web_apps/nzcvm_webapp/staging
   ./fetch-data.sh v2026.12.6 nzcvm_webapp-20261220/nzcvm-v2026.12.6
   ```

3. On Mantle, check everything. This changes nothing.

   ```bash
   sudo bash /mnt/new_data/web_apps/nzcvm_webapp/staging/nzcvm_webapp-20261220/install-public.sh --check
   ```

4. Run the same command without `--check`. The site is away for less than a
   minute. The installer stops before that if any check fails, if the trial of
   the new release fails, or if somebody's model is being generated or waiting.
   A finished model that is still being downloaded is cut off, so choose a quiet
   moment.

   If the switch itself fails, or the connection is lost, the installer brings
   the previous release back, which can take a few minutes. Its last line says
   whether that worked.

5. Open <https://quakecoresoft.canterbury.ac.nz/nzcvm_webapp/>, check that the
   basin outlines appear and that the page names the engine and the data of this
   release, and generate a small model. Afterwards, remove the staged copy.

The images go to the system disk, in `/home/nzcvm_webapp/.local/share/docker`, and
the installer wants 3 GiB free there. To see the app's images, and to remove one
that no installed release uses:

```bash
sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock image ls --all
sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock image rm IMAGE_ID
```

`/mnt/new_data/web_apps/README.txt` lists every app in that folder. Keep this
app's entry there up to date.

## Going back

From release 20261221 to the one before it:

```bash
sudo bash /mnt/new_data/web_apps/nzcvm_webapp/releases/20261221/rollback-public.sh
```

This can be run again if it is interrupted. It needs the previous release's
images and data, so do not remove them until the new release has proved itself.

Release 20261221 is release 20261220 without the page's note about the change
of engine. The two have the same backend image and the same data, so a page of
either works with the other.

Release 20261219 has the engine before this one, `velocity_modelling`, with its
numbered model versions. A page of that release which is open when release
20261220 takes over is told to reload, and one of release 20261220 which is open
after a rollback to it gets no answer until it is reloaded.

Release 20261218 was the move to the new drive. It cannot be returned to: its
images, and the containers from before the move, were removed to make room on
the system disk before release 20261220 was installed.

## Looking after it

```bash
systemctl status nzcvm_webapp.service
journalctl -u nzcvm_webapp.service -n 100     # the containers' own messages are here
```

The service restarts itself if either container stops, and after a reboot it
keeps trying until Docker and the drive are ready. A restart ends the models that
are being generated and empties `scratch/`.

The backend writes the basins' outlines from the data when it starts. If it
cannot, the data folder is not what the engine needs, and the service does not
come up: the journal names the file.

`scratch/` holds at most 50 GB. When it is full, the oldest finished models make
room for new ones.
