#!/usr/bin/env bash
# Called by nzcvm_webapp.service, as the nzcvm_webapp account.
set -euo pipefail

usage() {
    echo "Usage: $0 {prepare|run|healthy|stop|cleanup|trial}" >&2
    exit 2
}
(( $# == 1 )) || usage

service_release=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# sudo keeps the caller's folder, and compose fails in one that this account
# may not enter.
cd /
# Compose reads these settings from the environment.
set -a
source "$service_release/deployment.env"
NZCVM_WEBAPP_DATA_DIR="${NZCVM_WEBAPP_TEST_ROOT:-}/mnt/new_data/web_apps/nzcvm_webapp/data/$NZCVM_WEBAPP_DATA_NAME"
NZCVM_WEBAPP_SCRATCH_DIR="${NZCVM_WEBAPP_TEST_ROOT:-}/mnt/new_data/web_apps/nzcvm_webapp/scratch"
set +a
service_drive="${NZCVM_WEBAPP_TEST_ROOT:-}/mnt/new_data"
service_name=nzcvm_webapp.service
service_label=org.quakecore.nzcvm-webapp.service
service_docker=(docker --host unix:///run/user/1009/docker.sock)
service_compose=("${service_docker[@]}" compose -p nzcvm_webapp_release -f "$service_release/compose.yml")
service_trial_address=127.0.0.1:18888

wait_for_docker() {
    local deadline=$((SECONDS + 90))
    until timeout 5 "${service_docker[@]}" info --format '{{.ServerVersion}}' >/dev/null 2>&1; do
        (( SECONDS < deadline )) || { echo "Rootless Docker is not ready." >&2; return 1; }
        sleep 2
    done
}

# Refuse to act while somebody else's container holds one of our names.
check_names() {
    local containers name label
    containers=$("${service_docker[@]}" container ls --all --format "{{.Names}} {{.Label \"$service_label\"}}")
    while read -r name label; do
        case "$name" in
            nzcvm_webapp_backend|nzcvm_webapp_frontend)
                [[ "$label" == "$service_name" ]] || {
                    echo "Container $name does not belong to this service; leaving it alone." >&2
                    return 1
                }
                ;;
        esac
    done <<< "$containers"
}

wait_until_healthy() {
    local frontend=$1 deadline=$((SECONDS + 120)) state ended
    while (( SECONDS < deadline )); do
        # systemd gives the process that runs the containers as MAINPID. Ask
        # before looking at the container, so that a last answer is not missed.
        ended=0
        [[ -z "${MAINPID:-}" ]] || kill -0 "$MAINPID" 2>/dev/null || ended=1
        state=$("${service_docker[@]}" container inspect --format '{{.State.Status}} {{.State.Health.Status}}' "$frontend" 2>/dev/null || true)
        case "$state" in
            'running healthy') echo "$frontend is healthy."; return 0 ;;
            'running unhealthy'|exited*|dead*) echo "$frontend failed: $state" >&2; return 1 ;;
        esac
        (( ! ended )) || { echo "The service ended before $frontend was healthy." >&2; return 1; }
        sleep 2
    done
    echo "$frontend did not become healthy within 120 seconds." >&2
    return 1
}

case "$1" in
    prepare)
        # First, so that a start before the drive is there leaves no trace.
        mountpoint -q "$service_drive" || { echo "$service_drive is not mounted." >&2; exit 1; }
        [[ -r "$NZCVM_WEBAPP_DATA_DIR/$NZCVM_WEBAPP_DATA_MARKER" ]] || {
            echo "Cannot read $NZCVM_WEBAPP_DATA_DIR/$NZCVM_WEBAPP_DATA_MARKER." >&2
            exit 1
        }
        [[ -w "$NZCVM_WEBAPP_SCRATCH_DIR" ]] || {
            echo "Cannot write in $NZCVM_WEBAPP_SCRATCH_DIR." >&2
            exit 1
        }
        wait_for_docker
        for image in "$NZCVM_WEBAPP_BACKEND_IMAGE_ID" "$NZCVM_WEBAPP_FRONTEND_IMAGE_ID"; do
            "${service_docker[@]}" image inspect --format '{{.Id}}' "$image" >/dev/null || {
                echo "Image $image is not in this account's Docker." >&2
                exit 1
            }
        done
        check_names
        "${service_compose[@]}" down
        # No run outlives the containers, so whatever is here is left over.
        find "$NZCVM_WEBAPP_SCRATCH_DIR" -mindepth 1 -delete
        ;;
    run)
        exec "${service_compose[@]}" up --no-build --abort-on-container-exit
        ;;
    healthy)
        wait_until_healthy nzcvm_webapp_frontend
        ;;
    stop)
        check_names
        "${service_compose[@]}" stop --timeout 30
        ;;
    cleanup)
        check_names
        "${service_compose[@]}" down
        ;;
    trial)
        # Start this release beside the live one, check it and remove it again.
        service_compose=("${service_docker[@]}" compose -p nzcvm_webapp_trial -f "$service_release/compose.yml")
        export NZCVM_WEBAPP_NAME_PREFIX=trial- NZCVM_WEBAPP_PUBLISH=$service_trial_address
        trap '"${service_compose[@]}" down' EXIT
        trap 'exit 129' HUP
        trap 'exit 130' INT
        trap 'exit 143' TERM
        "${service_compose[@]}" down
        "${service_compose[@]}" up --no-build -d
        wait_until_healthy trial-nzcvm_webapp_frontend
        # The site must run the engine and the data that this release pins.
        trial_answer=$(curl --fail --silent --show-error --max-time 20 "http://$service_trial_address/$NZCVM_WEBAPP_CHECK_PATH")
        trial_runs=$(python3 -c '
import json
import sys

answer = json.load(sys.stdin)
print(answer["engine"], answer["data"])
' <<< "$trial_answer")
        [[ "$trial_runs" == "$NZCVM_WEBAPP_ENGINE_VERSION $NZCVM_WEBAPP_DATA_TAG" ]] || {
            echo "The trial runs engine and data '$trial_runs', not '$NZCVM_WEBAPP_ENGINE_VERSION $NZCVM_WEBAPP_DATA_TAG'." >&2
            exit 1
        }
        echo "The trial is healthy and runs engine $NZCVM_WEBAPP_ENGINE_VERSION with the data of $NZCVM_WEBAPP_DATA_TAG."
        ;;
    *) usage ;;
esac
