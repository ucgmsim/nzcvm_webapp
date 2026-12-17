#!/usr/bin/env bash
# Move the NZCVM web app to this release. Andrew runs it with sudo on Mantle,
# first with --check, which changes nothing. Until the new release has passed
# a trial beside the old containers, they keep serving the site. If anything
# goes wrong after that, they are brought back.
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
install_files=(compose.yml data.sha256 deployment.env nzcvm_webapp.service)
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
install_previous="$install_release/previous-nzcvm_webapp.service"
install_docker=(sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock)
install_label=org.quakecore.nzcvm-webapp.service
install_rollback="sudo bash $install_release/rollback-public.sh"
install_switching=0

install_exit() {
    local status=$? outcome
    trap - EXIT
    if (( install_switching )); then
        # The terminal may be gone, so from here on nothing may depend on it.
        trap '' HUP INT TERM PIPE
        set +e
        echo "The switch did not finish; bringing the old site back." >&2
        if setsid --wait bash "$install_release/rollback-public.sh" \
            < /dev/null > "$install_release/last-rollback.log" 2>&1; then
            outcome="The switch failed. The old site is back; the reason is above."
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

report_model_being_generated() {
    local running
    # The app makes this folder for each request and removes it afterwards; a
    # run is limited to 60 minutes.
    running=$("${install_docker[@]}" exec nzcvm_webapp_backend \
        find /tmp -mindepth 2 -maxdepth 2 -name nzcvm_output -mmin -70) \
        || refuse "Could not ask the old backend whether a model is being generated."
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
    refuse "Release $NZCVM_WEBAPP_RELEASE_ID is installed but is not running properly. See journalctl -u nzcvm_webapp.service, or return to the old site with: $install_rollback"
fi
! systemctl is-active --quiet nzcvm_webapp.service \
    || refuse "The old nzcvm_webapp.service is active, which this installer does not expect. Review it first."
[[ ! -e "$install_previous" ]] || cmp -s -- "$install_unit" "$install_previous" \
    || refuse "The installed unit differs from the one saved earlier in $install_previous. Review them first."

for part in backend frontend; do
    install_running=$(inspect "{{.State.Status}} {{.Image}} {{index .Config.Labels \"$install_label\"}}" "nzcvm_webapp_$part" || true)
    echo "nzcvm_webapp_$part: ${install_running:-absent}"
    pinned="NZCVM_WEBAPP_${part^^}_IMAGE_ID"
    case "$install_running" in
        "running ${!pinned} ") ;;
        "running "*" ") refuse "This is not the pinned image ${!pinned}. Pin the running image and cut the bundle again." ;;
        *) refuse "The old nzcvm_webapp_$part is not running. If an earlier attempt was cut short, first run: $install_rollback" ;;
    esac
done
"${install_docker[@]}" system df
df -h /home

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
[[ -e "$install_previous" ]] || install -o root -g root -m 644 "$install_unit" "$install_previous"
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
systemd-analyze verify "$install_release/nzcvm_webapp.service"

echo "Starting a trial of the new release beside the running site..."
sudo -u nzcvm_webapp "$install_release/container-service.sh" trial \
    || refuse "The trial of the new release failed. The old site is still running."
! report_model_being_generated || exit 1

echo "Switching. The site is away for about a minute."
install_switching=1
"${install_docker[@]}" update --restart=no nzcvm_webapp_frontend nzcvm_webapp_backend
"${install_docker[@]}" stop -t 30 nzcvm_webapp_frontend nzcvm_webapp_backend
"${install_docker[@]}" rename nzcvm_webapp_frontend nzcvm_webapp_frontend-pre-move
"${install_docker[@]}" rename nzcvm_webapp_backend nzcvm_webapp_backend-pre-move
# Replace the file in one step: half a unit would belong to no release.
install -o root -g root -m 644 "$install_release/nzcvm_webapp.service" "$install_unit.new"
mv -T -- "$install_unit.new" "$install_unit"
systemctl daemon-reload
systemctl enable nzcvm_webapp.service
systemctl reset-failed nzcvm_webapp.service
systemctl start nzcvm_webapp.service
systemctl is-active --quiet nzcvm_webapp.service || refuse "nzcvm_webapp.service is not active."
[[ $(inspect '{{.Image}} {{.State.Status}}' nzcvm_webapp_backend) == "$NZCVM_WEBAPP_BACKEND_IMAGE_ID running" ]] \
    || refuse "nzcvm_webapp_backend is not running the pinned image."
[[ $(inspect '{{.Image}} {{.State.Status}} {{.State.Health.Status}}' nzcvm_webapp_frontend) == "$NZCVM_WEBAPP_FRONTEND_IMAGE_ID running healthy" ]] \
    || refuse "nzcvm_webapp_frontend is not running the pinned image, or is not healthy."
curl --fail --silent --show-error --output /dev/null --max-time 20 http://127.0.0.1:8888/model-versions/list \
    || refuse "The new site does not answer on port 8888."
install_switching=0

echo "Release $NZCVM_WEBAPP_RELEASE_ID is serving the site from $install_app."
echo "Check https://quakecoresoft.canterbury.ac.nz/nzcvm_webapp/ in a browser."
echo "To return to the old site: $install_rollback"
