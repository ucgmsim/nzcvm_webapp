"""
End points for the NZCVM webapp backend.
"""

import logging
import os
import threading
import time
import uuid
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request, send_file
from flask_cors import CORS

from nzcvm_webapp.nzcvm_webapp_backend import model_versions, runs
from velocity_modelling.constants import MODEL_VERSIONS_ROOT

app = Flask(__name__)
CORS(app)  # Enable CORS for all routes

# Configure Flask for large file handling
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50MB max response
app.config["JSON_AS_ASCII"] = False  # Allow unicode in JSON responses

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = app.logger

# --- Configuration ---
# Made by startup.sh with generate_model_outlines.py.
GEOJSON_DIR = Path(os.environ.get("NZCVM_OUTLINES_DIR", "/app/outlines"))
MODEL_VERSIONS_DIR = MODEL_VERSIONS_ROOT
# Each request to the old address holds one of the process's 32 threads until its
# model is done, even if the sender has gone. Most must stay free for others.
old_requests = threading.BoundedSemaphore(8)


# --- Flask Route ---
@app.route("/model-versions/list", methods=["GET"])
def list_model_versions() -> Response:
    """List available model versions from YAML files in the model versions directory.

    Returns
    -------
    Response
        JSON response containing a list of available model versions with their
        corresponding GeoJSON files. A version is available if it has one.
    """
    try:
        if not MODEL_VERSIONS_DIR.exists():
            return jsonify({"error": "Model versions directory not found"}), 404

        if not GEOJSON_DIR.exists():
            return jsonify({"error": "GeoJSON directory not found"}), 404

        available = [
            path.stem
            for path in MODEL_VERSIONS_DIR.glob("*.yaml")
            if (GEOJSON_DIR / f"{path.stem}_basins.geojson").exists()
        ]
        return jsonify(
            {
                "model_versions": [
                    {
                        "version": version,
                        "display_version": model_versions.display_name(version),
                        "geojson_file": f"{version}_basins.geojson",
                        "yaml_file": f"{version}.yaml",
                        "base_version": version.split("_")[0],
                        "default": version == model_versions.DEFAULT_VERSION,
                    }
                    for version in model_versions.in_list_order(available)
                ]
            }
        )

    except Exception as e:  # noqa: BLE001 # Catch-all for unexpected errors in API endpoint
        logger.error(f"Error listing model versions: {e}")
        return jsonify({"error": "Failed to list model versions"}), 500


@app.route("/geojson/list", methods=["GET"])
def list_geojson_files() -> Response:
    """List available GeoJSON files from the regional directory.

    Returns
    -------
    Response
        JSON response containing a list of available GeoJSON files.
    """
    try:
        if not GEOJSON_DIR.exists():
            return jsonify({"error": "GeoJSON directory not found"}), 404

        # Find basin GeoJSON files
        geojson_files = []
        for file_path in GEOJSON_DIR.glob("*basins.geojson"):
            geojson_files.append(file_path.name)

        return jsonify({"files": sorted(geojson_files, reverse=True)})

    except Exception as e:  # noqa: BLE001 # Catch-all for unexpected errors in API endpoint
        logger.error(f"Error listing GeoJSON files: {e}")
        return jsonify({"error": "Failed to list GeoJSON files"}), 500


@app.route("/geojson/<filename>", methods=["GET"])
def serve_geojson_file(filename: str) -> Response | tuple[Response, int]:
    """Serve a GeoJSON file from the regional directory.

    Parameters
    ----------
    filename : str
        The name of the GeoJSON file to serve (must be .geojson)

    Returns
    -------
    Response | tuple[Response, int]
        The GeoJSON data as JSON, or error response with status code.
    """
    try:
        logger.info(f"Serving GeoJSON file: {filename}")

        # Validate filename to prevent path traversal attacks
        if ".." in filename or "/" in filename:
            logger.warning(f"Invalid filename attempted: {filename}")
            return jsonify({"error": "Invalid filename"}), 400

        file_path = GEOJSON_DIR / filename
        logger.info(f"Looking for file at: {file_path}")

        if not file_path.exists():
            logger.error(f"File not found: {file_path}")
            return jsonify({"error": "File not found"}), 404

        if not filename.endswith(".geojson"):
            logger.warning(f"Invalid file extension: {filename}")
            return jsonify({"error": "File must be a .geojson file"}), 400

        # Serve the uncompressed GeoJSON file directly
        try:
            logger.info(f"Serving GeoJSON file: {file_path}")

            # Check file permissions and properties
            if file_path.exists():
                file_stat = file_path.stat()
                logger.info(f"File size: {file_stat.st_size} bytes")
                logger.info(f"File permissions: {oct(file_stat.st_mode)}")
                logger.info(f"File readable: {file_path.is_file()}")
            else:
                # List directory contents for debugging
                logger.info(f"Directory contents: {list(GEOJSON_DIR.glob('*'))}")
                return jsonify({"error": "File not found after existence check"}), 404

            # Read and serve the uncompressed GeoJSON file
            import json

            with open(file_path, "r", encoding="utf-8") as geojson_file:
                geojson_data = json.load(geojson_file)

            logger.info(
                f"Successfully loaded JSON with {len(geojson_data)} top-level keys"
            )

            # Create response
            response = jsonify(geojson_data)
            response.headers["Content-Type"] = "application/json"
            response.headers["Cache-Control"] = "public, max-age=3600"
            response.headers["X-Content-Source"] = "uncompressed"  # Debug header

            logger.info(f"Successfully serving JSON for {filename}")
            return response

        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            logger.error(f"Error parsing file {filename}: {e}")
            return jsonify({"error": f"Invalid GeoJSON file format: {e!s}"}), 400

        except PermissionError as e:
            logger.error(f"Permission denied reading file {filename}: {e}")
            return jsonify({"error": "Permission denied accessing file"}), 403
        except OSError as e:
            logger.error(f"IO error reading file {filename}: {e}")
            return jsonify({"error": "Error reading file"}), 500
        except Exception as e:  # noqa: BLE001 # Catch-all for unexpected errors in API endpoint
            logger.error(f"Unexpected error serving file {filename}: {e}")
            return jsonify({"error": f"Unexpected error: {e!s}"}), 500

    except Exception as e:  # noqa: BLE001 # Catch-all for unexpected errors in API endpoint
        logger.error(f"Error serving GeoJSON file {filename}: {e}")
        return jsonify({"error": "Failed to serve GeoJSON file"}), 500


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
