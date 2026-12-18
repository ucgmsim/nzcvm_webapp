# The tag says what this is; the digest is what is used.
FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

WORKDIR /app

# The data folder is mounted here when the container starts. The team's standard
# settings for the engine name their files under this folder.
ENV NZCVM_DATA_ROOT=/nzcvm
# The outlines need the data, so startup.sh makes them and not this build.
ENV NZCVM_OUTLINES_DIR=/app/outlines

# Every package is a ready-made wheel with a known checksum, so nothing is
# compiled here. requirements-image.in says how to update the list.
COPY nzcvm_webapp/nzcvm_webapp_backend/requirements.lock /app/
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action ignore \
    --require-hashes --only-binary :all: -r requirements.lock

COPY nzcvm_webapp /app/nzcvm_webapp

# For the frontend container. This does not publish the port to the host.
EXPOSE 5000

CMD ["sh", "/app/nzcvm_webapp/nzcvm_webapp_backend/startup.sh"]
