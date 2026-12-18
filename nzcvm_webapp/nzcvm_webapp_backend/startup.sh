#!/bin/sh

# The workers have threads because a plain worker that sends a large model to a
# slow connection looks stuck, and would be killed at the time limit. There are
# many, because each download and each request to the old address holds one.
echo "Starting gunicorn..."
exec gunicorn --bind 0.0.0.0:5000 --workers 2 --threads 32 --timeout 120 \
    nzcvm_webapp.nzcvm_webapp_backend.app:app
