"""
End points for the NZCVM webapp backend.
"""

import logging
import uuid

from flask import Flask, Response, jsonify, request, send_file

from nzcvm_webapp.nzcvm_webapp_backend import runs
from nzcvm_webapp.nzcvm_webapp_backend.model_request import Refused, parse

app = Flask(__name__)

# Configure Flask for large file handling
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50MB max response
app.config["JSON_AS_ASCII"] = False  # Allow unicode in JSON responses

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = app.logger

BUSY = "The site is busy. Try again in a few minutes."


def refusal(refused: Refused) -> tuple[Response, int]:
    """Answer a request that the app does not carry out."""
    return jsonify({"error": str(refused), "field": refused.field}), 400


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
        run_id = runs.start(parse(request.get_json(silent=True)))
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
    if not zip_path.exists():
        return jsonify({"error": "No such model"}), 404
    response = send_file(
        zip_path,
        mimetype="application/zip",
        as_attachment=True,
        download_name=runs.download_name(run_id),
    )
    response.headers["Cache-Control"] = "no-store"
    return response, response.status_code
