## Introduction

The New Zealand Community Velocity Model (NZCVM) web app makes it easy to
generate models that describe the velocity of seismic wave propagation 
throughout New Zealand.

This repo contains all the files needed to set up this web app. Set up instructions
are below.

## Setting up the web app on `Mantle`

> **The app is installed from [`deploy/mantle/`](deploy/mantle/README.md).** Do not
> follow the instructions below on Mantle, and do not use the `nzcvm_webapp.service`
> file in this folder there. They describe the old deployment on
> `/mnt/mantle_data`, a failing RAID that must not be touched.

### Creating a user account

`Mantle` is a local server that runs most of our web applications. We will create a 
user account on `Mantle` called `nzcvm_webapp` that will run the `nzcvm_webapp` service:

 * `sudo useradd -m -s /bin/bash nzcvm_webapp` 
 where `-m` creates a home directory, and `-s /bin/bash` sets bash as the default shell
 * `sudo passwd nzcvm_webapp` to set a password

We will use `rootless docker` for this set up. If you need to install `rootless docker` 
on your system, follow [this guide](https://docs.docker.com/engine/security/rootless/). 
Otherwise, continue with the next step.

Access the `nzcvm_webapp` user's shell with
  * `sudo machinectl shell nzcvm_webapp@`

Now as the `nzcvm_webapp` user, run
  * `dockerd-rootless-setuptool.sh install`

Add `export DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock` to the `nzcvm_webapp` 
user's `~/.bashrc` file to point to the Docker socket:
  * `echo 'export DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock' >> ~/.bashrc`
* `source ~/.bashrc` (to reload the shell)

And finally, start `docker` (`--now`) and set it to automatically start
when the `nzcvm_webapp` user logs in (`enable`)
  * `systemctl --user enable --now docker`

Now we will log in to `Docker Hub` so we can `pull` the Docker container image 
containing this web application. 

### Logging in to Docker Hub
To start the log in process

`docker login`

The terminal will show a message like the following:

    USING WEB BASED LOGIN
    To sign in with credentials on the command line, use 'docker login -u <username>'

    Your one-time device confirmation code is: XXXX-XXXX
    Press ENTER to open your browser or submit your device code here: https://login.docker.com/activate

    Waiting for authentication in the browser…

If a web browser does not open automatically, copy the URL provided in the message and paste it into a 
web browser. On the web page that opens, enter the one-time device confirmation code provided in 
the message, and our organization's Docker Hub username and password to log in. After logging in to `Docker Hub` as the `nzcvm_webapp` user, exit and return to your usual account by running
  * `exit`

### Web application set up

* Create directories for the repo and NZCVM's required data resources
    * `sudo mkdir /mnt/mantle_data/nzcvm_webapp/src/nzcvm_webapp`
    * `sudo mkdir /mnt/mantle_data/nzcvm_webapp/src/nzcvm_data/`

* Give the `nzcvm_webapp` user all permissions for these directories
    * `sudo chown -R nzcvm_webapp:nzcvm_webapp /mnt/mantle_data/nzcvm_webapp`
    * `sudo chmod -R u+rwx /mnt/mantle_data/nzcvm_webapp`

* Copy the data resources required for the NZCVM code to `/mnt/mantle_data/nzcvm_webapp/src/nzcvm_data/`
    * e.g., use rsync or sftp

Get the `nzcvm_webapp` user's User ID (UID)
  * `id -u nzcvm_webapp`

Ensure that this UID is in the place of 1010 in the following line of 
[nzcvm_webapp.service](docker/nzcvm_webapp.service):
  * `Environment="DOCKER_HOST=unix:///run/user/1010/docker.sock"`

Now have `systemd` load the new unit file
  * `sudo systemctl daemon-reload`

And set the service to automatically start at start up
  * `sudo systemctl enable nzcvm_webapp.service`

The `nzcvm_webapp` user's Docker socket will normally only be available for running the 
container if the `nzcvm_webapp` user is logged in. However, we can keep `nzcvm_webapp`'s docker
socket active even if the `nzcvm_webapp` user is not logged in by enabling `linger` 
for the `nzcvm_webapp` user
  * `sudo loginctl enable-linger nzcvm_webapp`

Finally, to start the service, and make the web app publicly available
  * `cd /etc/systemd/system`
  * `sudo systemctl start nzcvm_webapp.service`

## Modifying the web app

Run the app on your own computer, with a copy of the data
([deploy/mantle/fetch-data.sh](deploy/mantle/fetch-data.sh) makes one):

```bash
NZCVM_DATA_DIR=~/nzcvm_data docker compose up --build
```

Then open <http://localhost:8888>. Run the tests with

```bash
uv run --no-project --with-requirements nzcvm_webapp/nzcvm_webapp_backend/requirements.lock \
    --with pytest --with playwright pytest tests -q
```

The tests of the page need Google Chrome and an internet connection.

To put a change on Mantle, make a new release as described in
[deploy/mantle/README.md](deploy/mantle/README.md). Images are no longer delivered
through Docker Hub.

### Model versions

The list comes from the installed `velocity-modelling` package. A version is
offered if the data has its tomography and the outlines of its basins; the
backend's log says why a version was left out. The names, their order and the
default are in
[model_versions.py](nzcvm_webapp/nzcvm_webapp_backend/model_versions.py).

To update the engine, change its version in `requirements.txt` and lock the
packages again. The command is in
[requirements-image.in](nzcvm_webapp/nzcvm_webapp_backend/requirements-image.in).

### Asking for a model from a script

A model can take much longer than a proxy waits for an answer, so a request only
starts it.

| Request | Answer |
| --- | --- |
| `POST run-nzcvm/start` with the configuration as JSON | `{"id": "..."}` |
| `GET run-nzcvm/<id>` | `{"state": "queued"}`, `"running"`, `"done"` or `"failed"`; 404 if there is no such run |
| `GET run-nzcvm/<id>/download` | The zip, once the state is `done` |

Finished models are removed after 24 hours, and all runs end if the service
restarts. [check_site.py](tests/live/check_site.py) has an example.

`POST run-nzcvm` still answers with the zip itself, for pages and scripts from
before December 2026. Through the public address it fails for models that take
longer than about two minutes.

## Where things are

- [index.html](index.html), [js](js), [css](css): the page
- [nzcvm_webapp/nzcvm_webapp_backend](nzcvm_webapp/nzcvm_webapp_backend): the backend and its image
  - [app.py](nzcvm_webapp/nzcvm_webapp_backend/app.py): the addresses that the page uses
  - [runs.py](nzcvm_webapp/nzcvm_webapp_backend/runs.py) and [run_model.py](nzcvm_webapp/nzcvm_webapp_backend/run_model.py): generating models in the background
  - [generate_model_outlines.py](nzcvm_webapp/nzcvm_webapp_backend/generate_model_outlines.py): the basin outlines on the map
- [nzcvm_webapp/nzcvm_webapp_frontend](nzcvm_webapp/nzcvm_webapp_frontend): the nginx image that serves the page
- [docker-compose.yml](docker-compose.yml): runs both on your own computer
- [deploy/mantle](deploy/mantle): the releases on Mantle
- [2p_nginx_config.conf](2p_nginx_config.conf): the part of 2p's nginx configuration that passes requests on to Mantle
