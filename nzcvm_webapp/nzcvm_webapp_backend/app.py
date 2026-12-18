"""The addresses of the NZCVM web app's backend.

The page asks ``api/settings`` and ``api/outlines`` once, ``api/preview``
whenever its form changes, and ``api/runs`` to generate a model.
"""

import logging
import os
import uuid
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_file

from nzcvm_webapp.nzcvm_webapp_backend import preview, runs, settings
from nzcvm_webapp.nzcvm_webapp_backend.model_request import Refused, parse

app = Flask(__name__)

# A request with 2,000 sites has about 150 kB.
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
app.config["JSON_AS_ASCII"] = False

logging.basicConfig(level=logging.INFO)
logger = app.logger

BUSY = "The site is busy. Try again in a few minutes."
RELOAD = "This page is out of date. Reload it."


def outlines_file() -> Path:
    """Return the file that startup.sh writes the basins' outlines into."""
    folder = Path(os.environ.get("NZCVM_OUTLINES_DIR", "/app/outlines"))
    return folder / "outlines.geojson"


def requested() -> object:
    """Return the request's body, parsed, or None if it is not JSON."""
    try:
        return request.get_json(force=True, silent=True)
    except RecursionError:
        # Brackets nested more deeply than the parser can follow.
        return None


def refusal(refused: Refused) -> tuple[Response, int]:
    """Answer a request that the app does not carry out."""
    return jsonify({"error": str(refused), "field": refused.field}), 400


@app.route("/api/settings", methods=["GET"])
def get_settings() -> Response:
    """Say what the form starts with, and what the site's limits are.

    Returns
    -------
    Response
        The engine's version, the data's release, the form's start values,
        the limits, and the tomography's extent as a ring of [longitude,
        latitude].
    """
    response = jsonify(
        {
            "engine": settings.engine_version(),
            "data": settings.data_tag(),
            "start": settings.START,
            "limits": {
                "model_bytes": settings.MAX_MODEL_BYTES,
                "sites": settings.MAX_SITES,
            },
            "extent": preview.extent(),
        }
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/api/outlines", methods=["GET"])
def get_outlines() -> tuple[Response, int]:
    """Send the basins' outlines, as GeoJSON in degrees.

    Returns
    -------
    tuple[Response, int]
        The file, or the status 404 if it has not been written.
    """
    if not outlines_file().exists():
        return jsonify({"error": "There are no outlines."}), 404
    response = send_file(outlines_file(), mimetype="application/geo+json")
    response.headers["Cache-Control"] = "no-cache"
    return response, response.status_code


@app.route("/api/preview", methods=["POST"])
def get_preview() -> tuple[Response, int]:
    """Tell what a request's model will be, without generating it.

    Returns
    -------
    tuple[Response, int]
        The grids, the points, the size, the time, the footprint and the
        configuration; or the status 400 with the reason, if the request
        would be refused.
    """
    try:
        seen = preview.preview(parse(requested()))
    except Refused as refused:
        return refusal(refused)
    response = jsonify(preview.as_json(seen))
    response.headers["Cache-Control"] = "no-store"
    return response, 200


@app.route("/run-nzcvm", methods=["POST"])
@app.route("/run-nzcvm/start", methods=["POST"])
def ask_for_a_reload() -> tuple[Response, int]:
    """Answer a page from an earlier release, which asks in another way.

    Returns
    -------
    tuple[Response, int]
        The status 410 and a sentence that such a page shows.
    """
    return jsonify({"error": RELOAD}), 410


@app.route("/api/runs", methods=["POST"])
def start_run() -> tuple[Response, int]:
    """Start generating a model.

    Returns
    -------
    tuple[Response, int]
        The run's ID, as ``{"id": ...}``, with the status 202. Ask for the
        run's state with it, and download the model when that is "done". The
        status is 400 for a request that is refused, with the reason, and 503
        if the site has no room for another run.
    """
    try:
        run_id = runs.start(parse(requested()))
    except Refused as refused:
        return refusal(refused)
    except runs.Busy:
        return jsonify({"error": BUSY}), 503
    return jsonify({"id": run_id}), 202


@app.route("/api/runs/<uuid:run_id>", methods=["GET"])
def run_state(run_id: uuid.UUID) -> tuple[Response, int]:
    """Say what a run is doing.

    Parameters
    ----------
    run_id : uuid.UUID
        The run's ID.

    Returns
    -------
    tuple[Response, int]
        ``{"state": ...}`` with "queued", "running", "done" or "failed", or the
        status 404 if there is no such run. Runs end with the service, and
        finished ones are removed after two hours.
    """
    state = runs.state(str(run_id))
    response = jsonify({"state": state} if state else {"error": "No such run"})
    response.headers["Cache-Control"] = "no-store"
    return response, 200 if state else 404


@app.route("/api/runs/<uuid:run_id>/download", methods=["GET"])
def download_run(run_id: uuid.UUID) -> tuple[Response, int]:
    """Send the zip of a run that is done.

    Parameters
    ----------
    run_id : uuid.UUID
        The run's ID.

    Returns
    -------
    tuple[Response, int]
        The zip, or the status 404 if there is none.
    """
    return send_zip(str(run_id))


def send_zip(run_id: str) -> tuple[Response, int]:
    """Answer with a run's zip.

    Parameters
    ----------
    run_id : str
        The run's ID.

    Returns
    -------
    tuple[Response, int]
        The zip, or the status 404 if there is none.
    """
    zip_path = runs.zip_path(run_id)
    try:
        response = send_file(
            zip_path,
            mimetype="application/zip",
            as_attachment=True,
            download_name=runs.download_name(run_id),
        )
    except FileNotFoundError:
        # There never was such a run, or it is being removed at this moment.
        return jsonify({"error": "No such model"}), 404
    response.headers["Cache-Control"] = "no-store"
    return response, response.status_code
