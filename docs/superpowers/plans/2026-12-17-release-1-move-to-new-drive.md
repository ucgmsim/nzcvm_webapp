# Release 1: Move the NZCVM Web App to Mantle's New Drive — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the NZCVM web app from `/mnt/new_data/web_apps/nzcvm_webapp` on Mantle, with the same images and data as today, installed by reviewed scripts and reversible with one command.

**Architecture:** A release folder holds a pinned compose file, a systemd unit and the scripts the unit calls. A root-run installer verifies a staged bundle, trials the new release beside the old containers, then switches over, keeping the old containers stopped under a `-pre-move` name. Any failure after the switch begins runs the same rollback script Andrew can run by hand.

**Tech Stack:** Bash 5.2, Docker Compose v2.35.1 on rootless Docker 28.1, systemd 255, Python 3.12 with pytest for tests.

**Spec:** `docs/superpowers/specs/2026-12-17-mantle-move-and-refresh-design.md` (release 1 only; releases 2 and 3 get their own plans)

## Global Constraints

- No script, test or command touches a path under `/mnt/mantle_data`, on Mantle, for any reason. That includes `ls`, `du` and `git status`.
- The old `nzcvm_webapp.service` unit is never started, stopped or restarted: its start runs `git pull` on the RAID and its stop reads a compose file there. `systemctl` verbs other than `is-active` and `show` run only while the new unit file is installed. `daemon-reload` and `reset-failed` are exempt.
- Andrew runs every sudo command on Mantle. The implementer never uses sudo there.
- Nothing is pulled from the internet at service start. Images are pinned by ID, with `pull_policy: never`.
- Release ID `20261218`. It is a name; it does not change if the installation date does.
- Backend image `sha256:0f3c9f872a8f4e82440c05830409517b79c76006839bd6f68d486119333e6b0c`; frontend image `sha256:9d9d546d6b0b0d072d35a9ebf14809e99e024f358020b8684128dea68ffa3df9`.
- Data: `ucgmsim/nzcvm_data` at `f8fc1c932e9ab07050856ed320b3236df2487c41` (380 files, 1.3 GB), installed as `data/nzcvm_data-f8fc1c9`.
- Account `nzcvm_webapp`: uid 1009, gid 1010, Docker socket `unix:///run/user/1009/docker.sock`. Host port 8888. Trial port `127.0.0.1:18888`.
- Container label `org.quakecore.nzcvm-webapp.service=nzcvm_webapp.service`. Compose project `nzcvm_webapp_release` (trial: `nzcvm_webapp_trial`). Neither may be `nzcvm_webapp`, the old deployment's project.
- Scripts start with `#!/usr/bin/env bash` and `set -euo pipefail`, and prefix every absolute path under `/mnt` and `/etc` with `${NZCVM_WEBAPP_TEST_ROOT:-}`, so tests run the real, whole scripts. They call `docker`, `sudo`, `systemctl`, `mountpoint`, `hostname`, `id`, `install`, `chown` and `curl` by bare name, so tests can stand in for them.
- Test command, from the repo root: `uv run --no-project --with pytest --with h5py --with numpy pytest tests -q`.
- Lint: `uvx ruff check . && uvx ruff format --check deploy tests`. Docstrings follow the repo's numpy convention.
- Work on branch `mantle-move`. Commit per task. Do not push without Andrew's word.

## Review Focus

1. **Someone's model is being generated when the installer is run.** The installer says so and exits with the old site untouched. (Task 4)
2. **Mantle reboots and the service starts before ZFS has mounted the drive.** The start fails without creating containers or folders, and systemd retries until the drive is there. (Task 1)
3. **The ssh session drops, or Andrew presses Ctrl-C, after the old containers stop.** The old site comes back by itself. (Task 4)
4. **The installer is run a second time**, after a success or after a failed attempt. After a success it says the release is already installed and changes nothing; after a failure it can simply be run again. (Task 4)
5. **A staged bundle or data folder is incomplete**, for example from an interrupted copy. It is refused by name before anything is installed, including when a file is absent from `SHA256SUMS`. (Task 4)

## File Structure

| File | Responsibility |
| --- | --- |
| `deploy/mantle/compose.yml` | The two containers, parameterised only by environment variables |
| `deploy/mantle/container-service.sh` | Everything the unit calls, plus the trial run |
| `deploy/mantle/install-public.sh` | Verify, install, trial, switch |
| `deploy/mantle/rollback-public.sh` | Return to the old containers |
| `deploy/mantle/fetch-data.sh` | Fresh data copy at one commit, without `.git` |
| `deploy/mantle/make-bundle.sh` | Assemble a release bundle and its `SHA256SUMS` |
| `deploy/mantle/releases/20261218/{deployment.env,nzcvm_webapp.service,data.sha256}` | This release's pinned facts |
| `deploy/mantle/README.md` | Layout, release and rollback procedure |
| `tests/mantle/conftest.py` | Fake Mantle: folder tree, stand-in commands, recorded state |
| `tests/mantle/test_*.py` | Script tests; no Docker, no sudo |
| `tests/live/check_site.py` | Saves and compares a running site over HTTP |
| `tests/live/rehearse_take_over.sh` | The real scripts against the workstation's real Docker |

Release 2 adds `--update` and image tarballs to `install-public.sh`. Do not build them now.

---

### Task 1: The pinned release and its service script

**Files:**
- Create: `deploy/mantle/compose.yml`, `deploy/mantle/container-service.sh`, `deploy/mantle/releases/20261218/deployment.env`, `deploy/mantle/releases/20261218/nzcvm_webapp.service`
- Test: `tests/mantle/conftest.py`, `tests/mantle/test_container_service.py`, `tests/mantle/test_release_files.py`

**Interfaces:**
- Produces: `container-service.sh {prepare|run|healthy|stop|cleanup|trial}`; exit 0 on success, 2 for bad usage, 1 otherwise. It reads `deployment.env` from its own folder.
- Produces: `deployment.env` keys `NZCVM_WEBAPP_RELEASE_ID`, `NZCVM_WEBAPP_BACKEND_IMAGE_ID`, `NZCVM_WEBAPP_FRONTEND_IMAGE_ID`, `NZCVM_WEBAPP_DATA_NAME`, `NZCVM_WEBAPP_MODEL_VERSIONS`.
- Produces (tests): pytest fixture `mantle`, an object with `root: Path` (the test root), `state: dict` (containers by name with `image`, `status`, `health`, `restart`, `label`; plus `mounted: bool`, `docker_delays: int`, `images: list[str]`), `calls: list[list[str]]`, and `run(script: Path, *args: str) -> subprocess.CompletedProcess`. Its stand-in `docker` fails the test on any subcommand it does not know, and every stand-in fails the test on an argument containing `/mnt/mantle_data`.

- [ ] **Step 1: Write the release files exactly as below**

`compose.yml` (this content has been trialled on Compose v2.35.1 and v5.5.0):

```yaml
name: nzcvm_webapp_release
services:
  nzcvm_webapp_backend:
    image: ${NZCVM_WEBAPP_BACKEND_IMAGE_ID:?}
    pull_policy: never
    container_name: ${NZCVM_WEBAPP_NAME_PREFIX:-}nzcvm_webapp_backend
    restart: "no"
    labels:
      org.quakecore.nzcvm-webapp.service: nzcvm_webapp.service
    volumes:
      - type: bind
        source: ${NZCVM_WEBAPP_DATA_DIR:?}
        target: /app/nzcvm_data
        read_only: true
        bind:
          create_host_path: false
    logging: &logging
      driver: local
      options: {max-size: 10m, max-file: "3"}
    networks: [nzcvm_network]
  nzcvm_webapp_frontend:
    image: ${NZCVM_WEBAPP_FRONTEND_IMAGE_ID:?}
    pull_policy: never
    container_name: ${NZCVM_WEBAPP_NAME_PREFIX:-}nzcvm_webapp_frontend
    restart: "no"
    labels:
      org.quakecore.nzcvm-webapp.service: nzcvm_webapp.service
    ports: ["${NZCVM_WEBAPP_PUBLISH:-8888}:80"]
    depends_on: [nzcvm_webapp_backend]
    healthcheck:
      test: ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1/model-versions/list"]
      interval: 60s
      timeout: 10s
      retries: 3
      start_period: 120s
      start_interval: 2s
    logging: *logging
    networks: [nzcvm_network]
networks:
  nzcvm_network:
    driver: bridge
```

`deployment.env`: the five keys above with the Global Constraints' values, and `NZCVM_WEBAPP_MODEL_VERSIONS="2p09 2p08 2p07 2p03 2p02"`.

`nzcvm_webapp.service` (`$R` stands for `/mnt/new_data/web_apps/nzcvm_webapp/releases/20261218`; write it out in full):

```ini
[Unit]
Description=NZCVM Webapp Service
Wants=network-online.target user@1009.service
After=network-online.target user@1009.service zfs-mount.service
RequiresMountsFor=/mnt/new_data/web_apps/nzcvm_webapp
# Keep retrying while Docker or the drive is not ready yet after a boot.
StartLimitIntervalSec=0

[Service]
Type=exec
User=nzcvm_webapp
Group=nzcvm_webapp
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStartPre=$R/container-service.sh prepare
ExecStart=$R/container-service.sh run
ExecStartPost=$R/container-service.sh healthy
ExecStop=-$R/container-service.sh stop
ExecStopPost=-$R/container-service.sh cleanup
TimeoutStartSec=240
TimeoutStopSec=60
Restart=always
RestartSec=15

[Install]
WantedBy=default.target
```

- [ ] **Step 2: Write the failing tests**

`test_release_files.py` checks, for every folder under `deploy/mantle/releases/`: the unit's five `container-service.sh` paths all contain `/releases/<folder name>/`; `NZCVM_WEBAPP_RELEASE_ID` equals the folder name; both image IDs match `^sha256:[0-9a-f]{64}$`; and no file under `deploy/mantle/` except `README.md` contains `/mnt/mantle_data`.

`test_container_service.py`:

```python
def test_prepare_waits_for_docker(mantle):            # state docker_delays=2
    assert result.returncode == 0
    assert len([c for c in mantle.calls if c[:2] == ["docker", "info"]]) == 3

def test_prepare_fails_before_docker_when_drive_is_not_mounted(mantle):
    assert result.returncode == 1
    assert "/mnt/new_data is not mounted" in result.stderr
    assert not any(c[0] == "docker" and "compose" in c for c in mantle.calls)

def test_prepare_fails_when_an_image_is_missing(mantle):
    assert BACKEND_ID in result.stderr

def test_prepare_fails_when_data_registry_is_unreadable(mantle):
    assert "nzcvm_registry.yaml" in result.stderr

@pytest.mark.parametrize("action", ["prepare", "stop", "cleanup"])
def test_container_without_our_label_is_left_alone(mantle, action):
    assert result.returncode == 1
    assert mantle.state["containers"]["nzcvm_webapp_backend"] == before

def test_run_is_foreground_and_stops_when_either_container_exits(mantle):
    assert up[up.index("compose") + 1 : up.index("compose") + 3] == ["-p", "nzcvm_webapp_release"]
    assert "--abort-on-container-exit" in up and "-d" not in up

def test_healthy_fails_when_frontend_is_unhealthy(mantle): ...returncode == 1
def test_trial_uses_its_own_names_project_and_port(mantle):
    assert trial_env["NZCVM_WEBAPP_NAME_PREFIX"] == "trial-"
    assert trial_env["NZCVM_WEBAPP_PUBLISH"] == "127.0.0.1:18888"
    assert "nzcvm_webapp_trial" in up
@pytest.mark.parametrize("fault", ["unhealthy", "wrong_model_list"])
def test_failed_trial_removes_its_containers(mantle, fault):
    assert result.returncode == 1
    assert not any(n.startswith("trial-") for n in mantle.state["containers"])
    assert "nzcvm_webapp_backend" in mantle.state["containers"]   # the live one
```

- [ ] **Step 3: Run the tests; expect failures because `container-service.sh` does not exist**

- [ ] **Step 4: Implement `container-service.sh`**

All Docker calls go to `docker --host unix:///run/user/1009/docker.sock`. Behaviour per action:
- `prepare`, in this order: `mountpoint -q /mnt/new_data`; data folder's `nzcvm_registry.yaml` readable; wait up to 90 s for `docker info`, trying every 2 s; both image IDs present; neither container name held by a container without our label; `compose down`.
- `run`: `exec` compose `up --no-build --abort-on-container-exit`.
- `healthy`: poll the frontend container's `{{.State.Status}} {{.State.Health.Status}}` every 2 s for up to 120 s. Succeed on `running healthy`; fail at once on `running unhealthy`, `exited` or `dead`.
- `stop`: compose `stop --timeout 30`. `cleanup`: compose `down`. Both check the label first and succeed when there is nothing to do.
- `trial`: compose `up -d` as project `nzcvm_webapp_trial`; wait as in `healthy`; `curl` `http://127.0.0.1:18888/model-versions/list` and require its `version` values, in order, to equal `NZCVM_WEBAPP_MODEL_VERSIONS`; always `compose down`, from an EXIT trap.

- [ ] **Step 5: Run the tests and lint; expect all to pass**

- [ ] **Step 6: Commit** — `git commit -m "Add the pinned release files and service script for Mantle"`

---

### Task 2: Data copy and release bundle

**Files:**
- Create: `deploy/mantle/fetch-data.sh`, `deploy/mantle/make-bundle.sh`, `deploy/mantle/releases/20261218/data.sha256`
- Test: `tests/mantle/test_bundle.py`

**Interfaces:**
- Produces: `fetch-data.sh COMMIT DEST`. `COMMIT` is the full 40-character SHA; `DEST` must not exist. Reads the repository URL from `NZCVM_DATA_URL`, default `https://github.com/ucgmsim/nzcvm_data.git`.
- Produces: `make-bundle.sh RELEASE_ID DEST`. `DEST` must not exist.
- Produces: `data.sha256`, in `sha256sum` format with paths starting `./`, sorted with `LC_ALL=C`, covering every file.
- Produces: bundle contents, the list Task 4 requires in `SHA256SUMS`: `compose.yml container-service.sh data.sha256 deployment.env install-public.sh nzcvm_webapp.service rollback-public.sh`.

- [ ] **Step 1: Write the failing tests**, using a small local git repository as `NZCVM_DATA_URL`

```python
def test_fetch_checks_out_the_commit_without_git(tmp_path):
    assert (dest / "nzcvm_registry.yaml").read_text() == OLD_CONTENT   # not the branch tip
    assert not (dest / ".git").exists()
def test_fetch_refuses_an_existing_destination(tmp_path): ...returncode != 0, folder unchanged
def test_fetch_failure_leaves_no_destination(tmp_path):      # unknown commit
    assert result.returncode != 0 and not dest.exists()
def test_fetch_refuses_unresolved_lfs_pointers(tmp_path):    # file beginning "version https://git-lfs"
    assert "ep2020.h5" in result.stderr
def test_bundle_lists_exactly_the_release_files(tmp_path):
    assert names_in(dest / "SHA256SUMS") == BUNDLE_FILES
    assert {p.name for p in dest.iterdir()} == BUNDLE_FILES | {"SHA256SUMS"}
def test_bundle_refuses_mismatched_release(tmp_path):        # unit naming another release
    assert result.returncode != 0 and not dest.exists()
```

- [ ] **Step 2: Run them; expect failures because the scripts do not exist**

- [ ] **Step 3: Implement both scripts.** Each works in `DEST.partial` and renames at the end. `fetch-data.sh` clones with `GIT_LFS_SKIP_SMUDGE=1`, checks out the commit, runs `git lfs install --local`, `git lfs pull` and `git lfs fsck`, then removes `.git`. Run the LFS commands only if `.gitattributes` mentions `filter=lfs`.

- [ ] **Step 4: Run the tests; expect all to pass**

- [ ] **Step 5: Make the manifest from a fresh copy on the workstation**

```bash
deploy/mantle/fetch-data.sh f8fc1c932e9ab07050856ed320b3236df2487c41 "$SCRATCH/nzcvm_data-f8fc1c9"
(cd "$SCRATCH/nzcvm_data-f8fc1c9" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) > deploy/mantle/releases/20261218/data.sha256
wc -l deploy/mantle/releases/20261218/data.sha256
```

Expected: `380`. Keep the folder for Task 6.

- [ ] **Step 6: Commit** — `git commit -m "Add the data copy and bundle scripts"`

---

### Task 3: Rollback to the old containers

**Files:**
- Create: `deploy/mantle/rollback-public.sh`
- Test: `tests/mantle/test_rollback.py`

**Interfaces:**
- Consumes: `container-service.sh cleanup` from the same folder; fixture `mantle`. `docker` runs through `sudo -u nzcvm_webapp`.
- Produces: `rollback-public.sh` (no arguments), used by Andrew and by `install-public.sh` on failure. Requires `previous-nzcvm_webapp.service` in its own folder.

- [ ] **Step 1: Write the failing tests**

```python
def test_rollback_restores_old_containers_and_unit(mantle):          # start: new release live
    old = mantle.state["containers"]
    assert old["nzcvm_webapp_backend"] == {**OLD_BACKEND, "status": "running", "restart": "always"}
    assert old["nzcvm_webapp_frontend"]["status"] == "running"
    assert not any(n.endswith("-pre-move") for n in old)
    assert mantle.unit.read_text() == OLD_UNIT
def test_old_unit_is_never_started_or_stopped(mantle):
    for call in mantle.systemctl_calls:   # each records the unit text at that moment
        if call.verb in {"start", "stop", "restart", "enable", "disable"}:
            assert call.unit_text == NEW_UNIT
def test_rollback_refuses_when_old_containers_are_gone(mantle):
    assert result.returncode == 1 and mantle.calls_that_change_anything == []
@pytest.mark.parametrize("partial", ["neither_renamed", "only_frontend_renamed", "both_renamed"])
def test_rollback_completes_from_any_partial_switch(mantle, partial):
    assert both old containers are running under their plain names
def test_rollback_run_twice_is_harmless(mantle): ...second returncode == 0, same state
def test_rollback_needs_root_on_mantle(mantle): ...returncode == 1 for another host and for uid 1000
```

- [ ] **Step 2: Run them; expect failures because the script does not exist**

- [ ] **Step 3: Implement.** Order matters: confirm both old containers exist under one name or the other (recognised by *not* having our label); if the installed unit is the new one, `systemctl stop` it; `container-service.sh cleanup`; put the old unit file back and `daemon-reload`; rename; `docker update --restart=always`; start the backend, then the frontend; poll `http://127.0.0.1:8888/model-versions/list` with `curl` for up to 120 s. Finish by printing that the site is back on the RAID.

- [ ] **Step 4: Run the tests and lint; expect all to pass**

- [ ] **Step 5: Commit** — `git commit -m "Add rollback to the pre-move containers"`

---

### Task 4: The installer

**Files:**
- Create: `deploy/mantle/install-public.sh`
- Test: `tests/mantle/test_install.py`

**Interfaces:**
- Consumes: a bundle folder from Task 2 with the data folder `nzcvm_data-f8fc1c9/` beside the bundle's files; `container-service.sh trial`; `rollback-public.sh`.
- Produces: `install-public.sh [--check]`. `--check` changes nothing. Exit 0 also means "already installed".

- [ ] **Step 1: Write the failing tests**

```python
def test_check_changes_nothing(mantle):
    assert result.returncode == 0 and mantle.snapshot() == before
    assert "Nothing was changed" in result.stdout
def test_install_switches_to_the_new_release(mantle):
    c = mantle.state["containers"]
    assert c["nzcvm_webapp_backend"]["image"] == BACKEND_ID
    assert c["nzcvm_webapp_backend-pre-move"] == {**OLD_BACKEND, "status": "exited", "restart": "no"}
    assert mantle.unit.read_text() == NEW_UNIT
    assert (release / "previous-nzcvm_webapp.service").read_text() == OLD_UNIT
def test_trial_finishes_before_the_old_containers_stop(mantle):
    assert index_of("trial-nzcvm_webapp_frontend removed") < index_of(["docker", "stop"])
def test_old_unit_is_never_started_or_stopped(mantle): ...as in Task 3

# Refusals: returncode 1, the message names the cause, old containers and unit unchanged
@pytest.mark.parametrize("fault, message", [
    ("running_backend_has_another_image", "cut the bundle again"),
    ("bundle_file_altered", "compose.yml"),
    ("bundle_file_not_in_sha256sums", "rollback-public.sh"),
    ("data_file_missing", "nzcvm_registry.yaml"),
    ("data_file_altered", "ep2020.h5"),
    ("data_has_an_extra_file", "extra.txt"),
    ("drive_not_mounted", "/mnt/new_data"),
    ("old_service_active", "nzcvm_webapp.service"),
    ("trial_unhealthy", "trial"),
    ("model_being_generated", "A model is being generated"),
])
def test_refusal_leaves_the_old_site_running(mantle, fault, message): ...

# Failures after the switch begins: the old site is running again and the exit status is not 0
@pytest.mark.parametrize("failure", [
    "docker_stop_fails", "second_rename_fails", "new_service_fails_to_start",
    "wrong_image_running", "sighup_during_start", "sigint_during_start"])
def test_failed_switch_restores_the_old_site(mantle, failure): ...

def test_install_can_be_repeated_after_a_failed_switch(mantle): ...second run succeeds
def test_second_install_reports_already_installed(mantle):
    assert result.returncode == 0 and "already installed" in result.stdout
    assert mantle.snapshot() == before
def test_installed_data_is_root_owned_and_world_readable(mantle): ...chown root:root called; every file o+r, every folder o+rx
```

- [ ] **Step 2: Run them; expect failures because the script does not exist**

- [ ] **Step 3: Implement the checks**, all before any change, in this order: host is `mantle` and uid 0; every file in Task 2's list is in `SHA256SUMS`, and `sha256sum --check` passes; `nzcvm_webapp` is 1009:1010; `/mnt/new_data` is a mount point; already installed (the installed unit equals the bundle's and the service is active with both pinned images), then exit 0; the old service is not active; both running containers have the pinned image IDs; the data matches `data.sha256` exactly, with no extra files, at its installed place if it is there, otherwise in staging. Print the running containers' image IDs, `docker system df` and free space on `/home`. Then report whether a model is being generated:

```bash
docker exec nzcvm_webapp_backend find /tmp -mindepth 2 -maxdepth 2 -name nzcvm_output -mmin -70
```

Output means one is (the app creates that folder for each request and removes it afterwards; runs are capped at 60 minutes). `--check` reports it and carries on; an install refuses.

- [ ] **Step 4: Implement the installation**: release folder (root:root, files 644, scripts 755) with the current unit saved as `previous-nzcvm_webapp.service`, unless that copy already exists; data copied to `data/.incoming-<name>`, made root-owned and `u=rwX,go=rX`, verified again, then renamed; `systemd-analyze verify` on the release's unit; `container-service.sh trial` as `nzcvm_webapp`; repeat the model-being-generated check.

- [ ] **Step 5: Implement the switch**, under a trap on EXIT, INT, TERM and HUP that runs `rollback-public.sh` and prints the last 60 journal lines if it has begun and not finished: `docker update --restart=no` on both; `docker stop --time 30`, frontend first; rename both with `-pre-move`; install the unit; `daemon-reload`, `enable`, `reset-failed`, `start`; require the service active, both containers on the pinned images and the frontend `running healthy`. Finish by printing the rollback command.

- [ ] **Step 6: Run the tests and lint; expect all to pass**

- [ ] **Step 7: Commit** — `git commit -m "Add the installer that moves the app to the new drive"`

---

### Task 5: Site comparison tool

**Files:**
- Create: `tests/live/check_site.py`, `tests/live/small_model.json`
- Test: `tests/test_check_site.py`

**Interfaces:**
- Produces: `check_site.py save URL DIR` (the page, the local scripts and styles it names, `model-versions/list`, and each listed outline file); `check_site.py compare URL DIR` (the same items now, against `DIR`); `check_site.py model URL DIR` (posts `small_model.json` to `run-nzcvm`, extracts the zip into `DIR`); `check_site.py compare-models DIR_A DIR_B`. Each prints one line per difference and exits 1 if there is any.

`small_model.json` takes about 25 seconds to generate:

```json
{"CALL_TYPE": "GENERATE_VELOCITY_MOD", "MODEL_VERSION": "2.09", "ORIGIN_LAT": -43.4776, "ORIGIN_LON": 172.687, "ORIGIN_ROT": 23.0, "EXTENT_X": 20, "EXTENT_Y": 20, "EXTENT_ZMAX": 10.0, "EXTENT_ZMIN": 0.0, "EXTENT_Z_SPACING": 0.4, "EXTENT_LATLON_SPACING": 0.4, "MIN_VS": 0.5, "TOPO_TYPE": "SQUASHED_TAPERED"}
```

- [ ] **Step 1: Write the failing tests** against a `http.server` running in a thread: an unchanged site compares equal; a changed script, a missing outline and a reordered model list are each reported by name; JSON that differs only in key order is equal; HDF5 files with a missing dataset, another shape, a changed `inbasin` cell, or `vs` off by a relative 1e-4 are each reported by dataset name; `vs` off by a relative 1e-7 is equal.

- [ ] **Step 2: Run them; expect failures**

- [ ] **Step 3: Implement.** Integer datasets must be identical; floating ones within a relative 1e-6. Say when they are bit-identical. Extract zips with Python's `zipfile`: the app's zips use LZMA, which `unzip` cannot read.

- [ ] **Step 4: Run the tests and lint. Also run `uvx deptry .` in a copy of the repo without `pyproject.toml`, as CI does; expect no new findings**

- [ ] **Step 5: Commit** — `git commit -m "Add a tool that compares a running site with a saved one"`

---

### Task 6: Rehearsal on the workstation's real Docker

**Files:**
- Create: `tests/live/rehearse_take_over.sh`

**Interfaces:**
- Consumes: all scripts; the data copy from Task 2 step 5; `check_site.py`.
- Produces: `rehearse_take_over.sh DATA_DIR`, printing `PASS` as its last line.

- [ ] **Step 1: Write the rehearsal.** It refuses to run on `mantle` or if any container named `*nzcvm_webapp*` exists. It builds a test root in a temporary folder. Stand-ins cover only what the workstation lacks: `hostname`, `id`, `sudo`, `chown`, `install` ownership, `mountpoint`, `systemd-analyze`, and a `systemctl` that runs the unit's `container-service.sh` actions in order. `docker` is the real one, with `--host` rewritten to `/run/user/1000/docker.sock`. The old deployment is the same two images started with `restart: always` as project `nzcvm_webapp`. It then runs:
  1. `save` and `model` on the old containers; keep the model as the reference.
  2. `install-public.sh --check`, then `install-public.sh`; `compare` and `compare-models` pass, and the backend's only mount is the new data folder, read-only.
  3. A second `install-public.sh` says "already installed".
  4. `docker kill` the new backend; the foreground `up` exits non-zero within 15 s.
  5. `rollback-public.sh`; `compare` passes and both old containers have restart policy `always`.
  6. An install during a running model request; it refuses and the request still completes.

  Its EXIT trap removes only the containers, networks and folder it created.

- [ ] **Step 2: Run it** — `tests/live/rehearse_take_over.sh "$SCRATCH/nzcvm_data-f8fc1c9"`. Expected last line: `PASS`. Fix the scripts, not the rehearsal, when it finds a fault, and add the fault to the unit tests.

- [ ] **Step 3: Save the reference model** for Task 8 in `$SCRATCH/reference-model/`.

- [ ] **Step 4: Commit** — `git commit -m "Add a rehearsal of the move on real Docker"`

---

### Task 7: Documentation

**Files:**
- Create: `deploy/mantle/README.md`
- Modify: `readme.md` (start of "Setting up the web app on `Mantle`")

- [ ] **Step 1: Write `deploy/mantle/README.md`**: what each file does; the layout under `/mnt/new_data/web_apps`; the steps of Task 8 as the procedure; how to roll back; where the logs are (`journalctl -u nzcvm_webapp.service`); and that `/mnt/mantle_data` must not be touched, with the reason.

- [ ] **Step 2: Add to `readme.md`**, above the old instructions: the app is installed from `deploy/mantle/`, and the instructions below and the root `nzcvm_webapp.service` describe the old deployment and must not be followed on Mantle. Release 3 removes them.

- [ ] **Step 3: Commit** — `git commit -m "Document the Mantle release procedure"`

---

### Task 8: The move

Each step says who does it. Stop at the first result that differs from what is expected.

- [ ] **Step 1 (implementer, workstation):** `check_site.py save https://quakecoresoft.canterbury.ac.nz/nzcvm_webapp/ "$SCRATCH/live-before"`. Expected: the page, its scripts and styles, the model list and five outline files are saved.

- [ ] **Step 2 (Andrew, Mantle):**

```bash
sudo install -d -o root -g root -m 755 /mnt/new_data/web_apps/nzcvm_webapp
sudo install -d -o arr65 -g arr65 -m 700 /mnt/new_data/web_apps/nzcvm_webapp/staging
```

- [ ] **Step 3 (implementer):** make the bundle and copy it to `/mnt/new_data/web_apps/nzcvm_webapp/staging/nzcvm_webapp-20261218/`. On Mantle, as `arr65`, copy `fetch-data.sh` to staging and run it there with the pinned commit and destination `staging/nzcvm_webapp-20261218/nzcvm_data-f8fc1c9`. Expected: `sha256sum --check --quiet` prints nothing for both `SHA256SUMS` (in the bundle) and `data.sha256` (in the data folder), and the data folder has 380 files.

- [ ] **Step 4 (Andrew, Mantle):**

```bash
sudo bash /mnt/new_data/web_apps/nzcvm_webapp/staging/nzcvm_webapp-20261218/install-public.sh --check
```

Expected: ends with "Nothing was changed". If it says the running images differ from the pinned ones, update `deployment.env` to the IDs it prints, repeat Task 6 with them, and cut the bundle again.

- [ ] **Step 5 (Andrew, Mantle):** tell the group the site will be away for about a minute, then run the same command without `--check`. Expected: ends with the rollback command.

- [ ] **Step 6 (implementer):** check, without sudo:
  - `systemctl is-active nzcvm_webapp.service` prints `active`.
  - On Mantle, `/proc/<pid>/mountinfo` of the running gunicorn and nginx processes has no `/dev/md127` line, and `/app/nzcvm_data` is on `tank`, mounted `ro`.
  - `cat /sys/fs/ext4/md127/errors_count` still prints 1023.
  - From the workstation, against the public address: `compare` with `live-before` finds nothing; `model`, then `compare-models` with the reference, finds nothing.

- [ ] **Step 7 (Andrew, browser):** open the public page, check that the outlines draw, and generate and download a small model.

- [ ] **Step 8 (implementer):** update the design's status and the project notes: what was installed, when, and the rollback command. Ask Andrew whether to push the branch and open a pull request.

If anything is wrong after step 5, Andrew runs:

```bash
sudo bash /mnt/new_data/web_apps/nzcvm_webapp/releases/20261218/rollback-public.sh
```

A real reboot test is not part of this plan because it would interrupt everyone on Mantle. Until Mantle next reboots, starting before the drive is mounted is covered only by Task 1's tests.
