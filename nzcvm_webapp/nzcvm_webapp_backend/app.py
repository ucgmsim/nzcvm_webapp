"""
End points for the NZCVM webapp backend.
"""

import logging
import threading
import time
import uuid

from flask import Flask, Response, abort, jsonify, request, send_file

from nzcvm_webapp.nzcvm_webapp_backend import runs

app = Flask(__name__)

# Configure Flask for large file handling
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50MB max response
app.config["JSON_AS_ASCII"] = False  # Allow unicode in JSON responses

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = app.logger

# Each request to the old address holds one of the process's 32 threads until its
# model is done, even if the sender has gone. Most must stay free for others.
old_requests = threading.BoundedSemaphore(8)


def requested_config() -> dict[str, str | float | int]:
    """Read the engine's configuration from the request.

    The request body must be a JSON object. See ``required_fields`` for the
    parameters that it must contain.

    Returns
    -------
    dict[str, str | float | int]
        The contents of the engine's configuration file.

    Raises
    ------
    werkzeug.exceptions.HTTPException
        (Specifically 400 BadRequest) If the request is not JSON or if
        required configuration fields are missing.
    """
    if not request.is_json:
        abort(400, description="Request must be JSON")

    config_data = request.get_json()
    logger.info("Received config data: %s", config_data)

    # Ensure all fields required by the engine are present
    # Use UPPERCASE keys for consistency with the NZCVM script
    required_fields = [
        "CALL_TYPE",
        "MODEL_VERSION",
        "ORIGIN_LAT",
        "ORIGIN_LON",
        "ORIGIN_ROT",
        "EXTENT_X",
        "EXTENT_Y",
        "EXTENT_ZMAX",
        "EXTENT_ZMIN",
        "EXTENT_Z_SPACING",
        "EXTENT_LATLON_SPACING",
        "MIN_VS",
        "TOPO_TYPE",
    ]
    # Check for missing fields
    missing_fields = [field for field in required_fields if field not in config_data]
    if missing_fields:
        abort(
            400,
            description=f"Missing required configuration fields: {', '.join(missing_fields)}",
        )

    # Set OUTPUT_DIR to a fixed path - not exposed via API
    config_data["OUTPUT_DIR"] = "/tmp/nzcvm_output"
    return config_data


@app.route("/run-nzcvm/start", methods=["POST"])
def start_run() -> tuple[Response, int]:
    """Start generating a model.

    Returns
    -------
    tuple[Response, int]
        The run's ID, as ``{"id": ...}``, with the status 202. Ask for the
        run's state with it, and download the model when that is "done".
    """
    return jsonify({"id": runs.start(requested_config())}), 202


@app.route("/run-nzcvm", methods=["POST"])
def generate_and_wait() -> tuple[Response, int]:
    """Generate a model and answer with it.

    This is how the page asked for a model before release 20261219. Such pages
    stay open, or in caches, for a while, and scripts may ask this way too. A
    proxy ends the request if the model takes longer than about two minutes, but
    the model is generated all the same.

    Returns
    -------
    tuple[Response, int]
        The zip, or an error with the status 500, or 503 if too many such
        requests are waiting.
    """
    config = requested_config()
    if not old_requests.acquire(blocking=False):
        error = (
            "Too many requests are waiting. Reload the page, or use run-nzcvm/start."
        )
        return jsonify({"error": error}), 503
    try:
        run_id = runs.start(config)
        while (state := runs.state(run_id)) in {"queued", "running"}:
            time.sleep(0.5)
    finally:
        old_requests.release()
    if state != "done":
        error = "NZCVM process failed. Check server logs for details."
        return jsonify({"error": error}), 500
    return send_zip(run_id)


@app.route("/run-nzcvm/<uuid:run_id>", methods=["GET"])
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
        finished ones are removed after a day.
    """
    state = runs.state(str(run_id))
    response = jsonify({"state": state} if state else {"error": "No such run"})
    response.headers["Cache-Control"] = "no-store"
    return response, 200 if state else 404


@app.route("/run-nzcvm/<uuid:run_id>/download", methods=["GET"])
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
