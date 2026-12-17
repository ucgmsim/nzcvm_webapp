# The tag says what this is; the digest is what is used.
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

WORKDIR /app

# The data folder is mounted here when the container starts.
ENV NZCVM_DATA_ROOT=/app/nzcvm_data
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
