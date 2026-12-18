#!/bin/sh
set -e

# The basins' outlines for the page's map, from the meshes in the data folder.
# Without them the data is not what the engine needs, and the app does not
# start.
python -m nzcvm_webapp.nzcvm_webapp_backend.outlines "$NZCVM_OUTLINES_DIR/outlines.geojson"

# The workers have threads because a plain worker that sends a large model to a
# slow connection looks stuck, and would be killed at the time limit. There are
# many, because each download holds one, and each preview for a moment.
echo "Starting gunicorn..."
exec gunicorn --bind 0.0.0.0:5000 --workers 2 --threads 32 --timeout 120 \
    nzcvm_webapp.nzcvm_webapp_backend.app:app
