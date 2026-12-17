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
├── data/nzcvm_data-<commit>/    read-only copy of nzcvm_data at that commit
└── staging/                     new releases, waiting to be installed
```

A release never changes once it is installed. Its images are named by ID and
its data by commit, and nothing is downloaded when the service starts. To change
anything, make a new release.

## Files in this folder

| File | Purpose |
| --- | --- |
| `compose.yml` | The two containers |
| `container-service.sh` | What the service runs; also starts a trial beside the live site |
| `install-public.sh` | Checks a release, tries it out, then switches to it |
| `rollback-public.sh` | Returns to the containers that ran before |
| `fetch-data.sh` | Makes a fresh copy of `nzcvm_data` at one commit |
| `make-bundle.sh` | Gathers a release's files and their checksums |
| `releases/<YYYYMMDD>/` | What is particular to one release: image IDs, data commit and checksums, service file |

## Installing a release

Steps 1 to 3 need no sudo.

1. On the workstation, run the tests and the rehearsal. The rehearsal uses the
   real images and data on the workstation's own Docker and takes a few minutes.

   ```bash
   uv run --no-project --with pytest --with h5py --with numpy pytest tests -q
   deploy/mantle/fetch-data.sh f8fc1c932e9ab07050856ed320b3236df2487c41 ~/nzcvm_data-f8fc1c9
   tests/live/rehearse_take_over.sh ~/nzcvm_data-f8fc1c9
   ```

2. Copy the release to Mantle.

   ```bash
   deploy/mantle/make-bundle.sh 20261218 /tmp/nzcvm_webapp-20261218
   rsync -a /tmp/nzcvm_webapp-20261218 deploy/mantle/fetch-data.sh \
       mantle:/mnt/new_data/web_apps/nzcvm_webapp/staging/
   ```

3. On Mantle, download the data into the staged release.

   ```bash
   cd /mnt/new_data/web_apps/nzcvm_webapp/staging
   ./fetch-data.sh f8fc1c932e9ab07050856ed320b3236df2487c41 nzcvm_webapp-20261218/nzcvm_data-f8fc1c9
   ```

4. On Mantle, check everything. This changes nothing.

   ```bash
   sudo bash /mnt/new_data/web_apps/nzcvm_webapp/staging/nzcvm_webapp-20261218/install-public.sh --check
   ```

5. Run the same command without `--check`. The site is away for less than a
   minute. The installer stops before that if any check fails, if the trial of
   the new release fails, or if somebody's model is being generated. It cannot
   see a finished model that is still downloading, so choose a quiet moment.

   If the switch itself fails, or the connection is lost, the installer brings
   the old site back, which can take a few minutes. Its last line says whether
   that worked.

6. Open <https://quakecoresoft.canterbury.ac.nz/nzcvm_webapp/>, check that the
   basin outlines appear, and generate a small model.

The app's folder and `staging` are made once:

```bash
sudo install -d -o root -g root -m 755 /mnt/new_data/web_apps/nzcvm_webapp
sudo install -d -o arr65 -g arr65 -m 700 /mnt/new_data/web_apps/nzcvm_webapp/staging
```

`/mnt/new_data/web_apps/README.txt` lists every app in that folder. Keep this
app's entry there up to date.

## Going back

```bash
sudo bash /mnt/new_data/web_apps/nzcvm_webapp/releases/20261218/rollback-public.sh
```

This can be run again if it is interrupted. From release 20261218 it returns to
the containers from before the move, which read their data from the failing RAID.
The old service file comes back too, and would use the RAID when Mantle next
starts, so stay there only for as long as it takes to fix the fault.

## Looking after it

```bash
systemctl status nzcvm_webapp.service
journalctl -u nzcvm_webapp.service -n 100     # the containers' own messages are here
```

The service restarts itself if either container stops, and after a reboot it
keeps trying until Docker and the drive are ready.

The stopped containers whose names end in `-pre-move` are the way back. Keep
them until the next release has proved itself.
