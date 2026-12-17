#!/bin/sh

# Make the simplified outlines of every model version that the data supports.
# A version without an outline file is not offered. The app starts even if one
# version fails, so that the others can be used.
echo "Generating model outlines..."
python -m nzcvm_webapp.nzcvm_webapp_backend.generate_model_outlines generate \
    --tolerance 0.02 --precision 3 --output "$NZCVM_OUTLINES_DIR"

# The workers have threads because a plain worker that sends a large model to a
# slow connection looks stuck, and would be killed at the time limit. There are
# many, because each download and each request to the old address holds one.
echo "Starting gunicorn..."
exec gunicorn --bind 0.0.0.0:5000 --workers 2 --threads 32 --timeout 120 \
    nzcvm_webapp.nzcvm_webapp_backend.app:app
