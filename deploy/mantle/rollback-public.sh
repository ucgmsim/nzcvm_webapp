#!/usr/bin/env bash
# Return to the release that this one replaced. Run with sudo on Mantle, or by
# install-public.sh when a switch fails. It can be run again at any time.
set -euo pipefail
[[ $(hostname -s) == mantle && $(id -u) == 0 ]] || {
    echo "Run this rollback with sudo on Mantle." >&2
    exit 1
}
rollback_release=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

refuse() {
    echo "$1" >&2
    exit 1
}

rollback_setting() {  # RELEASE_FOLDER NAME [VALUE_IF_THE_FOLDER_DOES_NOT_SAY]
    (source "$1/deployment.env" && echo "${!2:-${3:-}}")
}

rollback_id=$(rollback_setting "$rollback_release" NZCVM_WEBAPP_PREVIOUS_RELEASE_ID)
rollback_app="${NZCVM_WEBAPP_TEST_ROOT:-}/mnt/new_data/web_apps/nzcvm_webapp"
rollback_previous="$rollback_app/releases/$rollback_id"
rollback_unit="${NZCVM_WEBAPP_TEST_ROOT:-}/etc/systemd/system/nzcvm_webapp.service"
rollback_docker=(sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock)

# Everything that the previous release needs, before anything stops.
[[ -f "$rollback_previous/nzcvm_webapp.service" ]] \
    || refuse "There is no release $rollback_id to return to."
if cmp -s -- "$rollback_unit" "$rollback_release/nzcvm_webapp.service"; then
    rollback_unit_is_new=1
elif cmp -s -- "$rollback_unit" "$rollback_previous/nzcvm_webapp.service"; then
    rollback_unit_is_new=0
else
    refuse "The installed nzcvm_webapp.service belongs to neither this release nor release $rollback_id."
fi
rollback_data="$rollback_app/data/$(rollback_setting "$rollback_previous" NZCVM_WEBAPP_DATA_NAME)"
# Release 20261219 names neither its data's marker file nor its check address.
rollback_marker=$(rollback_setting "$rollback_previous" NZCVM_WEBAPP_DATA_MARKER nzcvm_registry.yaml)
rollback_check=$(rollback_setting "$rollback_previous" NZCVM_WEBAPP_CHECK_PATH model-versions/list)
[[ -r "$rollback_data/$rollback_marker" ]] || refuse "The data of release $rollback_id is not in $rollback_data: there is no $rollback_marker."
rollback_backend=$(rollback_setting "$rollback_previous" NZCVM_WEBAPP_BACKEND_IMAGE_ID)
rollback_frontend=$(rollback_setting "$rollback_previous" NZCVM_WEBAPP_FRONTEND_IMAGE_ID)
for image in "$rollback_backend" "$rollback_frontend"; do
    "${rollback_docker[@]}" image inspect --format '{{.Id}}' "$image" > /dev/null 2>&1 \
        || refuse "Image $image of release $rollback_id is not in Docker any more."
done

previous_runs() {
    local template='{{.Image}} {{.State.Status}}'
    systemctl is-active --quiet nzcvm_webapp.service \
        && [[ $("${rollback_docker[@]}" container inspect --format "$template" nzcvm_webapp_backend) == "$rollback_backend running" ]] \
        && [[ $("${rollback_docker[@]}" container inspect --format "$template" nzcvm_webapp_frontend) == "$rollback_frontend running" ]]
}

if (( rollback_unit_is_new )); then
    systemctl stop nzcvm_webapp.service
    # Replace the file in one step: half a unit would belong to no release.
    install -o root -g root -m 644 "$rollback_previous/nzcvm_webapp.service" "$rollback_unit.new"
    mv -T -- "$rollback_unit.new" "$rollback_unit"
fi
# Also when the file was already back: an earlier rollback may have stopped here.
systemctl daemon-reload
if ! previous_runs 2>/dev/null; then
    # It fails if systemd has nothing to forget about the unit.
    systemctl reset-failed nzcvm_webapp.service || true
    # If a stop is still under way, systemd waits for it and then starts.
    systemctl start nzcvm_webapp.service
    previous_runs || refuse "Release $rollback_id was started, but it is not running its own images."
fi

for (( attempt = 1; ; attempt++ )); do
    if curl --fail --silent --output /dev/null --max-time 10 "http://127.0.0.1:8888/$rollback_check"; then
        break
    fi
    (( attempt < 60 )) || refuse "Release $rollback_id was started, but the site does not answer."
    sleep 2
done
echo "Release $rollback_id is serving the site again."
