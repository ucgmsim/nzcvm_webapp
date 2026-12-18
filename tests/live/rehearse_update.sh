#!/usr/bin/env bash
# Rehearse an update on the workstation: the real release scripts, images and
# data on real Docker, starting from the release that is installed on Mantle.
# Only what needs Mantle or root is stood in for. It takes about eight minutes.
#
# The installed release may be 20261219, which has the engine before this one:
# its models are asked for in its own way. A release after it is asked as the new
# one is, and if both have the same engine and data, their models must be equal.
#
# Do not change this file while it runs: bash reads it as it goes.
set -euo pipefail

if (( $# != 4 )); then
    echo "Usage: $0 PREVIOUS_RELEASE PREVIOUS_DATA RELEASE_ID DATA_DIR" >&2
    echo "PREVIOUS_RELEASE is a copy of the folder installed on Mantle, such as" >&2
    echo "/mnt/new_data/web_apps/nzcvm_webapp/releases/20261220. The two data" >&2
    echo "folders are copies made by fetch-data.sh, and may be the same one." >&2
    exit 2
fi
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
previous=$(cd -- "$1" && pwd)
previous_data=$(cd -- "$2" && pwd)
release_id=$3
data=$(cd -- "$4" && pwd)
site=http://127.0.0.1:8888/
setting() { (source "$1/deployment.env" && echo "${!2:-}"); }
previous_id=$(setting "$previous" NZCVM_WEBAPP_RELEASE_ID)
# Release 20261219 does not name the address that answers when its site is up.
previous_check=$(setting "$previous" NZCVM_WEBAPP_CHECK_PATH)
engine_before() { [[ "$previous_check" != api/settings ]]; }

[[ $(hostname -s) != mantle ]] || { echo "Never rehearse on Mantle." >&2; exit 1; }
docker=(docker --host "unix:///run/user/$(id -u)/docker.sock")
existing=$("${docker[@]}" ps --all --filter name=nzcvm_webapp --format '{{.Names}}')
[[ -z "$existing" ]] || { echo "Remove these containers first: $existing" >&2; exit 1; }
for port in 8888 18888; do
    [[ -z $(ss -H -ltn "sport = :$port") ]] || { echo "Port $port is in use." >&2; exit 1; }
done

work=$(mktemp -d)
root="$work/root"
systemd="$work/systemd"
app="$root/mnt/new_data/web_apps/nzcvm_webapp"
bundle="$app/staging/nzcvm_webapp-$release_id"
unit="$root/etc/systemd/system/nzcvm_webapp.service"
images=()

clean_up() {
    local status=$? project image
    trap - EXIT
    set +e
    if [[ -f "$systemd/main" ]]; then kill "$(<"$systemd/main")" 2>/dev/null; fi
    if (( status )); then
        echo "--- last lines of the service's log" >&2
        tail -n 40 "$systemd/journal" >&2
    fi
    for project in nzcvm_webapp_release nzcvm_webapp_trial; do
        "${docker[@]}" ps --all --quiet --filter "label=com.docker.compose.project=$project" \
            | xargs --no-run-if-empty "${docker[@]}" rm --force >/dev/null
        "${docker[@]}" network ls --quiet --filter "label=com.docker.compose.project=$project" \
            | xargs --no-run-if-empty "${docker[@]}" network rm >/dev/null
    done
    "${docker[@]}" rm nzcvm_webapp_backend-pre-move nzcvm_webapp_frontend-pre-move >/dev/null 2>&1
    # The tested images must not get lost with the bundle.
    for image in "${images[@]}"; do
        "${docker[@]}" image inspect "$image" >/dev/null 2>&1 \
            || "${docker[@]}" image load < "$bundle/images.tar.gz"
    done
    chmod 700 "$work/closed" 2>/dev/null
    rm -rf -- "$work"
    (( status )) || echo PASS
    exit "$status"
}
trap clean_up EXIT
trap 'exit 130' INT TERM HUP

step() { echo; echo "=== $1"; }
fail() { echo "FAILED: $1" >&2; exit 1; }
check_site() {
    uv run --quiet --no-project --with h5py --with numpy python "$repo/tests/live/check_site.py" "$@"
}
# What the page of release 20261219 sends for a small model: WIDTH_KM
old_request() {
    cat <<JSON
{"CALL_TYPE": "GENERATE_VELOCITY_MOD", "MODEL_VERSION": "2.09", "ORIGIN_LAT": -43.4776,
 "ORIGIN_LON": 172.687, "ORIGIN_ROT": 23.0, "EXTENT_X": $1, "EXTENT_Y": 20, "EXTENT_ZMAX": 10.0,
 "EXTENT_ZMIN": 0.0, "EXTENT_Z_SPACING": 0.4, "EXTENT_LATLON_SPACING": 0.4, "MIN_VS": 0.5,
 "TOPO_TYPE": "SQUASHED_TAPERED"}
JSON
}
# Generate a small model with the previous release, and unpack it: FOLDER
previous_model() {
    if engine_before; then old_model "$1"; else check_site model "$site" "$1"; fi
}
# The same with the engine before this one: FOLDER [WIDTH_KM]
old_model() {
    local run
    run=$(curl --fail --silent --json "$(old_request "${2:-20}")" "${site}run-nzcvm/start" | grep -oE '[0-9a-f-]{36}')
    until [[ $(curl --fail --silent "${site}run-nzcvm/$run") == *'"done"'* ]]; do
        [[ $(curl --silent "${site}run-nzcvm/$run") != *failed* ]] || fail "the previous release's run failed"
        sleep 1
    done
    mkdir -- "$1"
    curl --fail --silent --output "$1/model.zip" "${site}run-nzcvm/$run/download"
    unzip -q "$1/model.zip" -d "$1"
    rm -- "$1/model.zip"
}
on_mantle() {
    PATH="$work/bin:$PATH" NZCVM_WEBAPP_TEST_ROOT="$root" REHEARSAL="$work" "$@"
}
wait_for_site() {
    local attempt
    for (( attempt = 0; attempt < 60; attempt++ )); do
        # The new release answers at the first address, the previous one at the second.
        if curl --fail --silent --output /dev/null "${site}api/settings" \
            || curl --fail --silent --output /dev/null "${site}model-versions/list"; then return; fi
        sleep 1
    done
    fail "the site does not answer"
}
check_previous_release_is_back() {
    local name part
    cmp -- "$unit" "$previous/nzcvm_webapp.service"
    for part in backend frontend; do
        name=$(setting "$previous" "NZCVM_WEBAPP_${part^^}_IMAGE_ID")
        [[ $("${docker[@]}" inspect --format '{{.Image}} {{.State.Status}}' "nzcvm_webapp_$part") == "$name running" ]] \
            || fail "nzcvm_webapp_$part is not the previous release's, running"
    done
    on_mantle systemctl is-active nzcvm_webapp.service || fail "the service is not active"
    wait_for_site
    check_site compare "$site" "$work/before"
    curl --fail --silent --output /dev/null "$site${previous_check:-model-versions/list}" \
        || fail "the previous release does not answer at its own address"
    check_kept_containers
}
check_kept_containers() {
    [[ $("${docker[@]}" ps --all --filter name=pre-move --format '{{.ID}} {{.State}}' | sort) == "$kept" ]] \
        || fail "the containers from before the move were touched"
}
start_run() {  # WIDTH_KM: a general grid with the new release, 30 km deep
    curl --fail --silent "${site}api/runs" --json "{\"purpose\": \"general\", \"origin_lat\": -43.53,
        \"origin_lon\": 172.63, \"rotation\": 0, \"extent_x_km\": $1, \"extent_y_km\": $1, \"depth_km\": 30,
        \"spacing_xy_m\": 400, \"spacing_z_m\": 400, \"basins\": true, \"min_vs\": 500, \"taper\": true,
        \"offshore\": true, \"averaging\": true, \"format\": \"hdf5\"}" | grep -oE '[0-9a-f-]{36}'
}
run_state() { curl --silent --output /dev/null --write-out '%{http_code}' "${site}api/runs/$1"; }

step "Make the stand-ins"
mkdir -p "$work/bin" "$systemd" "$(dirname -- "$unit")" "$(dirname -- "$bundle")"
write_command() { cat > "$work/bin/$1"; chmod +x "$work/bin/$1"; }
write_command hostname <<'SH'
#!/bin/sh
echo mantle
SH
write_command id <<'SH'
#!/bin/sh
case "$*" in -u) echo 0 ;; "-u nzcvm_webapp") echo 1009 ;; "-g nzcvm_webapp") echo 1010 ;; *) exit 1 ;; esac
SH
write_command chown <<'SH'
#!/bin/sh
SH
write_command systemd-analyze <<'SH'
#!/bin/sh
test -f "$2"
SH
write_command mountpoint <<'SH'
#!/bin/sh
test "$2" = "$NZCVM_WEBAPP_TEST_ROOT/mnt/new_data"
SH
write_command journalctl <<'SH'
#!/bin/sh
tail -n 60 "$REHEARSAL/systemd/journal"
SH
write_command sudo <<'SH'
#!/usr/bin/env bash
# Like the real one, pass on none of the caller's settings.
[[ "$1 $2" == "-u nzcvm_webapp" ]] || exit 1
for name in $(compgen -e NZCVM_); do [[ $name == NZCVM_WEBAPP_TEST_ROOT ]] || unset "$name"; done
exec "${@:3}"
SH
write_command install <<'SH'
#!/usr/bin/env bash
kept=()
while (( $# )); do
    case "$1" in -o|-g) shift 2 ;; *) kept+=("$1"); shift ;; esac
done
exec /usr/bin/install "${kept[@]}"
SH
write_command docker <<SH
#!/usr/bin/env bash
[[ "\$1 \$2" == "--host unix:///run/user/1009/docker.sock" ]] || exit 1
exec $(command -v docker) --host unix:///run/user/$(id -u)/docker.sock "\${@:3}"
SH
write_command systemctl <<'SH'
#!/usr/bin/env bash
# Run the loaded unit's own commands in systemd's order. As with the real one,
# the work goes on if the client dies, and a start waits for a stop under way.
set -uo pipefail
state="$REHEARSAL/systemd"
if [[ "$1" != --work ]]; then exec setsid --fork --wait "$0" --work "$@"; fi
shift
if [[ "$1" == start || "$1" == stop ]]; then exec 8> "$state/lock"; flock 8; fi
unit="$NZCVM_WEBAPP_TEST_ROOT/etc/systemd/system/nzcvm_webapp.service"
act() {
    local line
    while read -r line; do
        line=${line#*=}
        "$NZCVM_WEBAPP_TEST_ROOT"${line#-} < /dev/null >> "$state/journal" 2>&1 || return 1
    done < <(grep "^$1=" "$state/loaded")
}
running() { [[ -f "$state/main" ]] && kill -0 "$(<"$state/main")" 2>/dev/null; }
finish() {
    local second
    rm -f "$state/active"
    act ExecStop
    for (( second = 0; second < 60; second++ )); do running || break; sleep 1; done
    ! running || kill "$(<"$state/main")"
    act ExecStopPost
}
case "$1" in
    daemon-reload) cp "$unit" "$state/loaded" ;;
    enable|reset-failed) ;;
    is-active) running && [[ -e "$state/active" ]] ;;
    stop) finish ;;
    start)
        if running && [[ -e "$state/active" ]]; then exit 0; fi
        rm -f "$state/status"
        act ExecStartPre || { act ExecStopPost; exit 1; }
        command=$(sed -n 's/^ExecStart=//p' "$state/loaded")
        setsid bash -c '"${@:2}"; echo $? > "$1/status"' - "$state" "$NZCVM_WEBAPP_TEST_ROOT"$command \
            < /dev/null >> "$state/journal" 2>&1 8>&- &
        echo $! > "$state/main"
        MAINPID=$(<"$state/main") act ExecStartPost || { finish; exit 1; }
        if [[ -e "$state/fail-start" ]] && grep -q "$(<"$state/fail-start")" "$state/loaded"; then finish; exit 1; fi
        touch "$state/active"
        ;;
    *) exit 1 ;;
esac
SH
touch "$systemd/journal"

step "Start the installed release, $previous_id"
mkdir -p "$app/releases" "$app/data"
# As that release's installer left it.
install -d -m 700 "$app/scratch"
cp -R -- "$previous" "$app/releases/$previous_id"
cp -R --reflink=auto -- "$previous_data" "$app/data/$(setting "$previous" NZCVM_WEBAPP_DATA_NAME)"
for part in backend frontend; do
    "${docker[@]}" create --name "nzcvm_webapp_$part-pre-move" \
        "$(setting "$previous" "NZCVM_WEBAPP_${part^^}_IMAGE_ID")" > /dev/null
done
kept=$("${docker[@]}" ps --all --filter name=pre-move --format '{{.ID}} {{.State}}' | sort)
cp "$previous/nzcvm_webapp.service" "$unit"
on_mantle systemctl daemon-reload
on_mantle systemctl start nzcvm_webapp.service
wait_for_site
check_site save "$site" "$work/before"
previous_model "$work/previous-model"

step "Make the bundle, and forget its images"
"$repo/deploy/mantle/make-bundle.sh" "$release_id" "$bundle"
data_name=$(setting "$bundle" NZCVM_WEBAPP_DATA_NAME)
if [[ "$data_name" == "$(setting "$previous" NZCVM_WEBAPP_DATA_NAME)" ]]; then
    # As on Mantle: data that is installed already is not staged again.
    echo "The data, $data_name, is installed already."
    data_is_new=false
else
    cp -R --reflink=auto -- "$data" "$bundle/$data_name"
    data_is_new=true
fi
ls -lh "$bundle/images.tar.gz"
images=("$(setting "$bundle" NZCVM_WEBAPP_BACKEND_IMAGE_ID)" "$(setting "$bundle" NZCVM_WEBAPP_FRONTEND_IMAGE_ID)")
installed="$(setting "$previous" NZCVM_WEBAPP_BACKEND_IMAGE_ID) $(setting "$previous" NZCVM_WEBAPP_FRONTEND_IMAGE_ID)"
for image in "${images[@]}"; do
    # As on Mantle: an image that the installed release runs is there already.
    if [[ " $installed " == *" $image "* ]]; then echo "$image is in use, and stays."; continue; fi
    "${docker[@]}" image rm --force "$image" > /dev/null
    ! "${docker[@]}" image inspect "$image" > /dev/null 2>&1 || fail "$image is still there"
done

step "Check"
output=$(on_mantle bash "$bundle/install-public.sh" --check)
echo "$output"
[[ "$output" == *"Nothing was changed"* && ! -e "$app/releases/$release_id" ]] || fail "--check changed something"
if "$data_is_new" && [[ -e "$app/data/$data_name" ]]; then fail "--check installed the data"; fi

step "Install while the installed release generates a model"
if engine_before; then
    old_model "$work/during" &
    request=$!
    for (( second = 0; second < 20; second++ )); do
        [[ -z $(find "$app/scratch" -name nzcvm_output) ]] || break
        sleep 1
    done
else
    # Large enough to be under way while the installer checks the data.
    run=$(start_run 300)
fi
if output=$(on_mantle bash "$bundle/install-public.sh" 2>&1); then fail "it did not refuse"; fi
[[ "$output" == *"A model is being generated"* ]] || fail "it refused for another reason: $output"
if engine_before; then
    wait "$request" || fail "the model request was cut off"
    check_site compare-models "$work/previous-model" "$work/during"
else
    until [[ $(curl --silent "${site}api/runs/$run") == *'"done"'* ]]; do
        [[ $(curl --silent "${site}api/runs/$run") == *'"'@(queued|running|done)'"'* ]] || fail "the run was cut off"
        sleep 1
    done
    echo "It refused, and the model was finished."
fi
check_previous_release_is_back

step "A new release that does not start"
echo "/releases/$release_id/" > "$systemd/fail-start"
if on_mantle bash "$bundle/install-public.sh" > "$work/failed.log" 2>&1; then fail "it reported success"; fi
grep -E "Loaded image|The trial is healthy" "$work/failed.log"
tail -n 1 "$work/failed.log"
[[ $(tail -n 1 "$work/failed.log") == *"Release $previous_id is back"* ]] || fail "$(<"$work/failed.log")"
rm "$systemd/fail-start"
check_previous_release_is_back

step "Lose the connection while the old release is being stopped"
# Half a request keeps nginx, and so the stop, waiting for its 30 seconds.
exec 9<> /dev/tcp/127.0.0.1/8888
printf 'GET / HTTP/1.1\r\n' >&9
env PATH="$work/bin:$PATH" NZCVM_WEBAPP_TEST_ROOT="$root" REHEARSAL="$work" \
    setsid bash "$bundle/install-public.sh" > "$work/interrupted.log" 2>&1 &
installer=$!
for (( tenth = 0; tenth < 900; tenth++ )); do
    if pgrep --pgroup "$installer" --full 'systemctl --work stop' > /dev/null; then break; fi
    kill -0 "$installer" 2>/dev/null || break
    sleep 0.1
done
sleep 2
pgrep --pgroup "$installer" --full 'systemctl --work stop' > /dev/null \
    || fail "the stop was not waiting: $(<"$work/interrupted.log")"
kill -HUP -- "-$installer"
if wait "$installer"; then fail "the interrupted installer reported success"; fi
exec 9>&-
tail -n 1 "$work/interrupted.log"
[[ $(tail -n 1 "$work/interrupted.log") == *"Release $previous_id is back"* ]] || fail "$(<"$work/interrupted.log")"
check_previous_release_is_back

step "Install"
on_mantle bash "$bundle/install-public.sh"
check_site save "$site" "$work/new-site"
check_site model "$site" "$work/new-model"
if ! engine_before && ! "$data_is_new" \
    && [[ $(setting "$bundle" NZCVM_WEBAPP_ENGINE_VERSION) == "$(setting "$previous" NZCVM_WEBAPP_ENGINE_VERSION)" ]]; then
    # The same engine and data: the update must not change a model.
    check_site compare-models "$work/previous-model" "$work/new-model"
fi
answer=$(curl --silent --write-out '%{http_code}' --json "$(old_request 20)" "${site}run-nzcvm/start")
[[ "$answer" == *"This page is out of date. Reload it."*410 ]] || fail "a page of release 20261219 gets: $answer"
echo "A page of release 20261219 is told to reload."
mounts=$("${docker[@]}" inspect --format '{{range .Mounts}}{{println .Source .Destination .RW}}{{end}}' nzcvm_webapp_backend | sort | grep .)
expected=$(printf '%s\n' "$app/data/$(setting "$bundle" NZCVM_WEBAPP_DATA_NAME) /nzcvm false" "$app/scratch /scratch true" | sort)
[[ "$mounts" == "$expected" ]] || fail "unexpected mounts: $mounts"
[[ $(stat -c %a "$app/scratch") == 700 ]] || fail "others can read scratch"
check_kept_containers

step "Install again"
output=$(on_mantle bash "$bundle/install-public.sh")
[[ "$output" == *"already installed"* ]] || fail "a second installation said: $output"
echo "$output"

step "The release after this one, while this one generates a model"
next="$app/staging/next"
cp -R --reflink=auto -- "$bundle" "$next"
sed -i "s#/releases/$release_id/#/releases/20990101/#" "$next/nzcvm_webapp.service"
sed -i "s/^NZCVM_WEBAPP_RELEASE_ID=.*/NZCVM_WEBAPP_RELEASE_ID=20990101/; s/^NZCVM_WEBAPP_PREVIOUS_RELEASE_ID=.*/NZCVM_WEBAPP_PREVIOUS_RELEASE_ID=$release_id/" "$next/deployment.env"
(cd -- "$next" && find . -maxdepth 1 -type f ! -name SHA256SUMS -printf '%P\0' | sort -z | xargs -0 sha256sum > "$work/sums" && mv "$work/sums" SHA256SUMS)
output=$(on_mantle bash "$next/install-public.sh" --check 2>&1)
[[ "$output" == *"Every check passed"* && "$output" != *"being generated"* ]] || fail "the next release said: $output"
# Large enough to be under way while the installer checks the data.
run=$(start_run 300)
if output=$(on_mantle bash "$next/install-public.sh" 2>&1); then fail "it did not refuse"; fi
[[ "$output" == *"A model is being generated"* ]] || fail "it refused for another reason: $output"
until [[ $(curl --silent "${site}api/runs/$run") == *'"done"'* ]]; do sleep 1; done
echo "It refused, and the model was finished."
rm -rf -- "$next"

step "Kill the backend during a run; the service must notice, and recover when restarted"
run=$(start_run 300)
sleep 3
"${docker[@]}" kill nzcvm_webapp_backend
for (( second = 0; second < 15; second++ )); do [[ -e "$systemd/status" ]] && break; sleep 1; done
[[ -e "$systemd/status" && $(<"$systemd/status") != 0 ]] || fail "the service did not stop with an error"
echo "The service ended with status $(<"$systemd/status") after about $second s."
on_mantle systemctl start nzcvm_webapp.service
check_site compare "$site" "$work/new-site"
[[ $(run_state "$run") == 404 && -z $(ls "$app/scratch") ]] || fail "the dead run was not cleared"

step "Roll back, from a folder that the service's account cannot enter"
mkdir "$work/closed"
(cd "$work/closed" && chmod 000 . && on_mantle bash "$app/releases/$release_id/rollback-public.sh")
check_previous_release_is_back
previous_model "$work/after-rollback"
check_site compare-models "$work/previous-model" "$work/after-rollback"

step "Install again after the rollback"
output=$(on_mantle bash "$app/releases/$release_id/install-public.sh")
echo "$output" | tail -n 3
[[ "$output" == *"To return to release $previous_id"* ]] || fail "the second update said: $output"
check_site compare "$site" "$work/new-site"
check_site model "$site" "$work/new-model-again"
check_site compare-models "$work/new-model" "$work/new-model-again"
