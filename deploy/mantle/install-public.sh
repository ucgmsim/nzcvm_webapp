#!/usr/bin/env bash
# Replace the running release of the NZCVM web app with this one. Andrew runs it
# with sudo on Mantle, first with --check, which changes nothing. The running
# release keeps serving the site until this one has passed a trial beside it. If
# anything goes wrong after that, it is brought back.
set -euo pipefail
umask 022

refuse() {
    echo "$1" >&2
    exit 1
}

install_check=0
case "$*" in
    '') ;;
    --check) install_check=1 ;;
    *) echo "Usage: $0 [--check]" >&2; exit 2 ;;
esac
[[ $(hostname -s) == mantle && $(id -u) == 0 ]] || refuse "Run this installer with sudo on Mantle."

install_stage=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -- "$install_stage"
install_scripts=(container-service.sh install-public.sh rollback-public.sh)
install_files=(compose.yml data.sha256 deployment.env images.tar.gz nzcvm_webapp.service)
for filename in "${install_scripts[@]}" "${install_files[@]}"; do
    grep -q "^[0-9a-f]\{64\}  $filename\$" SHA256SUMS || refuse "SHA256SUMS does not list $filename."
done
sha256sum --check --quiet SHA256SUMS || refuse "This bundle is damaged or incomplete; copy it to staging again."

source ./deployment.env
install_drive="${NZCVM_WEBAPP_TEST_ROOT:-}/mnt/new_data"
install_app="$install_drive/web_apps/nzcvm_webapp"
install_release="$install_app/releases/$NZCVM_WEBAPP_RELEASE_ID"
install_data="$install_app/data/$NZCVM_WEBAPP_DATA_NAME"
install_unit="${NZCVM_WEBAPP_TEST_ROOT:-}/etc/systemd/system/nzcvm_webapp.service"
install_scratch="$install_app/scratch"
install_previous_id=$NZCVM_WEBAPP_PREVIOUS_RELEASE_ID
install_previous="$install_app/releases/$install_previous_id"
install_docker=(sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock)
install_label=org.quakecore.nzcvm-webapp.service
install_images=("$NZCVM_WEBAPP_BACKEND_IMAGE_ID" "$NZCVM_WEBAPP_FRONTEND_IMAGE_ID")
install_rollback="sudo bash $install_release/rollback-public.sh"
install_switching=0

install_exit() {
    local status=$? outcome
    trap - EXIT
    if (( install_switching )); then
        # The terminal may be gone, so from here on nothing may depend on it.
        trap '' HUP INT TERM PIPE
        set +e
        echo "The switch did not finish; bringing release $install_previous_id back." >&2
        if setsid --wait bash "$install_release/rollback-public.sh" \
            < /dev/null > "$install_release/last-rollback.log" 2>&1; then
            outcome="The switch failed. Release $install_previous_id is back; the reason is above."
        else
            outcome="THE SITE IS DOWN: the switch failed, and so did the return. Run: $install_rollback"
        fi
        cat "$install_release/last-rollback.log" >&2
        journalctl -u nzcvm_webapp.service -n 60 --no-pager >&2
        echo "$outcome" >&2
    fi
    exit "$status"
}
trap install_exit EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Succeed only if a folder holds exactly the files in data.sha256, unaltered.
verify_data() {
    local folder=$1
    [[ -d "$folder" ]] || refuse "There is no data folder $folder."
    diff <(sed 's/^[0-9a-f]*  /f /' "$install_stage/data.sha256" | LC_ALL=C sort) \
        <(cd -- "$folder" && find . ! -type d -printf '%y %p\n' | LC_ALL=C sort) \
        || refuse "$folder has missing (<) or unexpected (>) files."
    (cd -- "$folder" && sha256sum --check --quiet "$install_stage/data.sha256") \
        || refuse "$folder has altered files."
}

inspect() {
    "${install_docker[@]}" container inspect --format "$1" "$2" 2>/dev/null
}

image_is_there() {
    "${install_docker[@]}" image inspect --format '{{.Id}}' "$1" > /dev/null 2>&1
}

report_model_being_generated() {
    local running
    # The app makes this folder for each run and removes it when the run ends. A
    # run is stopped after two hours. Release 20261218 kept it in /tmp.
    # shellcheck disable=SC2016  # the container's shell expands it
    running=$("${install_docker[@]}" exec nzcvm_webapp_backend sh -c \
        'find "${NZCVM_SCRATCH_DIR:-/tmp}" -mindepth 2 -maxdepth 2 -name nzcvm_output -mmin -130') \
        || refuse "Could not ask the running backend whether a model is being generated."
    [[ -n "$running" ]] || return 1
    echo "A model is being generated on the site now. Wait for it to finish before switching." >&2
}

[[ $(id -u nzcvm_webapp) == 1009 && $(id -g nzcvm_webapp) == 1010 ]] \
    || refuse "The nzcvm_webapp account is not 1009:1010."
mountpoint -q "$install_drive" || refuse "$install_drive is not mounted."

if cmp -s -- "$install_unit" nzcvm_webapp.service; then
    if systemctl is-active --quiet nzcvm_webapp.service \
        && [[ $(inspect '{{.Image}}' nzcvm_webapp_backend) == "$NZCVM_WEBAPP_BACKEND_IMAGE_ID" ]] \
        && [[ $(inspect '{{.Image}}' nzcvm_webapp_frontend) == "$NZCVM_WEBAPP_FRONTEND_IMAGE_ID" ]]; then
        echo "Release $NZCVM_WEBAPP_RELEASE_ID is already installed and running. Nothing was changed."
        exit 0
    fi
    refuse "Release $NZCVM_WEBAPP_RELEASE_ID is installed but is not running properly. See journalctl -u nzcvm_webapp.service, or return to release $install_previous_id with: $install_rollback"
fi
cmp -s -- "$install_unit" "$install_previous/nzcvm_webapp.service" \
    || refuse "The installed nzcvm_webapp.service is not that of release $install_previous_id, which this release replaces."
systemctl is-active --quiet nzcvm_webapp.service \
    || refuse "Release $install_previous_id is not active. This installer replaces a release that works; see journalctl -u nzcvm_webapp.service."
for part in backend frontend; do
    install_running=$(inspect "{{.State.Status}} {{.Image}} {{index .Config.Labels \"$install_label\"}}" "nzcvm_webapp_$part" || true)
    echo "nzcvm_webapp_$part: ${install_running:-absent}"
    install_expected=$(source "$install_previous/deployment.env" && name="NZCVM_WEBAPP_${part^^}_IMAGE_ID" && echo "${!name}")
    [[ "$install_running" == "running $install_expected nzcvm_webapp.service" ]] \
        || refuse "nzcvm_webapp_$part is not running the image of release $install_previous_id."
done
"${install_docker[@]}" system df
df -h /home
install_load=0
for image in "${install_images[@]}"; do image_is_there "$image" || install_load=1; done
if (( install_load )); then
    # Docker unpacks the images twice on the system disk before it has loaded them.
    install_free=$(df --output=avail --block-size=1 /home | tail -n 1)
    (( install_free >= 3 * 1024 ** 3 )) \
        || refuse "Loading the images needs 3 GiB free on the system disk. Make room first."
fi

if [[ -e "$install_data" ]]; then
    install_data_source=$install_data
else
    install_data_source="$install_stage/$NZCVM_WEBAPP_DATA_NAME"
fi
echo "Checking the data in $install_data_source..."
verify_data "$install_data_source"

if (( install_check )); then
    report_model_being_generated || true
    echo "Every check passed. Nothing was changed."
    exit 0
fi
! report_model_being_generated || exit 1

echo "Installing release $NZCVM_WEBAPP_RELEASE_ID beside the running site..."
install -d -o root -g root -m 755 "$install_app" "$install_app/data" "$install_app/releases" "$install_release"
install -d -o nzcvm_webapp -g nzcvm_webapp -m 700 "$install_scratch"
if [[ "$install_stage" != "$install_release" ]]; then
    install -o root -g root -m 755 "${install_scripts[@]}" "$install_release/"
    install -o root -g root -m 644 "${install_files[@]}" SHA256SUMS "$install_release/"
fi
if [[ ! -e "$install_data" ]]; then
    install_incoming="$install_app/data/.incoming-$NZCVM_WEBAPP_DATA_NAME"
    rm -rf -- "$install_incoming"
    cp -R --reflink=auto -- "$install_data_source" "$install_incoming"
    chown -R root:root -- "$install_incoming"
    chmod -R u=rwX,go=rX -- "$install_incoming"
    verify_data "$install_incoming"
    mv -T -- "$install_incoming" "$install_data"
fi
if (( install_load )); then
    echo "Loading the images..."
    "${install_docker[@]}" image load < "$install_release/images.tar.gz"
    for image in "${install_images[@]}"; do
        image_is_there "$image" || refuse "The bundle did not contain image $image."
    done
fi
systemd-analyze verify "$install_release/nzcvm_webapp.service"

echo "Starting a trial of the new release beside the running site..."
sudo -u nzcvm_webapp "$install_release/container-service.sh" trial \
    || refuse "The trial of the new release failed. Release $install_previous_id is still running."
! report_model_being_generated || exit 1

echo "Switching. The site is away for about a minute."
install_switching=1
systemctl stop nzcvm_webapp.service
# Replace the file in one step: half a unit would belong to no release.
install -o root -g root -m 644 "$install_release/nzcvm_webapp.service" "$install_unit.new"
mv -T -- "$install_unit.new" "$install_unit"
systemctl daemon-reload
systemctl enable nzcvm_webapp.service
# It fails if systemd has nothing to forget about the unit.
systemctl reset-failed nzcvm_webapp.service || true
systemctl start nzcvm_webapp.service
systemctl is-active --quiet nzcvm_webapp.service || refuse "nzcvm_webapp.service is not active."
[[ $(inspect '{{.Image}} {{.State.Status}}' nzcvm_webapp_backend) == "$NZCVM_WEBAPP_BACKEND_IMAGE_ID running" ]] \
    || refuse "nzcvm_webapp_backend is not running the pinned image."
[[ $(inspect '{{.Image}} {{.State.Status}} {{.State.Health.Status}}' nzcvm_webapp_frontend) == "$NZCVM_WEBAPP_FRONTEND_IMAGE_ID running healthy" ]] \
    || refuse "nzcvm_webapp_frontend is not running the pinned image, or is not healthy."
curl --fail --silent --show-error --output /dev/null --max-time 20 "http://127.0.0.1:8888/$NZCVM_WEBAPP_CHECK_PATH" \
    || refuse "The new site does not answer on port 8888."
install_switching=0

echo "Release $NZCVM_WEBAPP_RELEASE_ID is serving the site from $install_app."
echo "Check https://quakecoresoft.canterbury.ac.nz/nzcvm_webapp/ in a browser."
echo "To return to release $install_previous_id: $install_rollback"
