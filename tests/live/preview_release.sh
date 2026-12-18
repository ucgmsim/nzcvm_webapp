#!/usr/bin/env bash
# Run a release's pinned images on this computer, with its real data, and check
# everything that a user relies on. It takes about ten minutes, and its largest
# model needs 5 GB in the temporary folder for a moment.
set -euo pipefail

if (( $# < 2 || $# > 3 )); then
    echo "Usage: $0 RELEASE_ID DATA_DIR [KEEP_DIR]" >&2
    echo "DATA_DIR is a copy made by fetch-data.sh. The small models are kept in" >&2
    echo "KEEP_DIR, if given." >&2
    exit 2
fi
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
release="$repo/deploy/mantle/releases/$1"
data=$(cd -- "$2" && pwd)
keep=${3:-}
[[ -z "$keep" || ! -e "$keep" ]] || { echo "$keep already exists." >&2; exit 1; }
[[ $(hostname -s) != mantle ]] || { echo "Never run a preview on Mantle." >&2; exit 1; }

work=$(mktemp -d)
mkdir "$work/scratch" "$work/models"
site=http://127.0.0.1:18889/
set -a
source "$release/deployment.env"
NZCVM_WEBAPP_DATA_DIR=$data
NZCVM_WEBAPP_SCRATCH_DIR="$work/scratch"
NZCVM_WEBAPP_NAME_PREFIX=preview-
NZCVM_WEBAPP_PUBLISH=127.0.0.1:18889
set +a
compose=(docker compose -p nzcvm_webapp_preview -f "$repo/deploy/mantle/compose.yml")
backend=preview-nzcvm_webapp_backend

clean_up() {
    local status=$?
    trap - EXIT
    set +e
    (( status == 0 )) || docker logs --tail 40 "$backend" >&2
    # The containers made the runs, so a container removes them.
    "${compose[@]}" down > /dev/null 2>&1
    rm -rf -- "$work"
    (( status )) || echo PASS
    exit "$status"
}
trap clean_up EXIT
trap 'exit 130' INT TERM HUP

step() { echo; echo "=== $1"; }
fail() { echo "FAILED: $1" >&2; exit 1; }
python() {
    uv run --quiet --no-project --python 3.13 \
        --with-requirements "$repo/nzcvm_webapp/nzcvm_webapp_backend/requirements.lock" \
        --with playwright python "$@"
}
check_site() { python "$repo/tests/live/check_site.py" "$@"; }
post() {  # ADDRESS JSON: prints the status, then the answer
    curl --silent --output "$work/answer" --write-out '%{http_code}\n' --json "$2" "$site$1"
    cat "$work/answer"; echo
}
state_of() { curl --fail --silent "${site}api/runs/$1" | grep -oE 'queued|running|done|failed'; }
wait_until_done() {  # RUN SECONDS
    local began=$SECONDS state
    until [[ $(state_of "$1") == "done" ]]; do
        state=$(state_of "$1")
        [[ "$state" != failed ]] || fail "run $1 failed"
        (( SECONDS - began < $2 )) || fail "run $1 is still $state after $2 s"
        sleep 1
    done
}
# A request for a general grid around Christchurch: EXTENT_KM DEPTH_KM SPACING_M
general() {
    cat <<JSON
{"purpose": "general", "origin_lat": -43.53, "origin_lon": 172.63, "rotation": 0,
 "extent_x_km": $1, "extent_y_km": $1, "depth_km": $2, "spacing_xy_m": $3, "spacing_z_m": $3,
 "basins": true, "min_vs": 500, "taper": true, "offshore": true, "averaging": true, "format": "hdf5"}
JSON
}
start() {  # JSON: prints the run's id
    curl --fail --silent --json "$1" "${site}api/runs" | grep -oE '[0-9a-f-]{36}'
}

echo "Checking the data against the release's list..."
(cd -- "$data" && sha256sum --check --quiet "$release/data.sha256") || fail "this is not the release's data"

step "Start the pinned images"
"${compose[@]}" up --detach --quiet-pull
for (( second = 0; second < 120; second++ )); do
    health=$(docker container inspect --format '{{.State.Health.Status}}' preview-nzcvm_webapp_frontend)
    [[ "$health" != healthy ]] || break
    sleep 1
done
[[ "$health" == healthy ]] || fail "the site is not healthy"
echo "Healthy after $second s."

step "Nothing old from a cache"
# Cloudflare and browsers keep scripts for hours, so their addresses must change
# with their contents, and the page that names them must always be fresh.
page=$(curl --fail --silent "$site")
scripts=$(grep -oE '(src|href)="(js|css)/[^"]*"' <<< "$page")
echo "$scripts" | head -n 2
[[ $(wc -l <<< "$scripts") == 8 ]] || fail "expected 7 scripts and a stylesheet"
! grep -vE '\?v=[0-9a-f]{12}"$' <<< "$scripts" || fail "these have no version"
curl --fail --silent --head "$site" | grep -i '^cache-control: no-cache' || fail "the page may be kept"

step "The engine, the data and the outlines"
check_site save "$site" "$work/site"
python - "$work/site" <<'PY'
import json
import os
import sys
from pathlib import Path

site = Path(sys.argv[1])
settings = json.loads((site / "api/settings").read_text())
pinned = (os.environ["NZCVM_WEBAPP_ENGINE_VERSION"], os.environ["NZCVM_WEBAPP_DATA_TAG"])
assert (settings["engine"], settings["data"]) == pinned, (settings["engine"], settings["data"])
outlines = json.loads((site / "api/outlines").read_text())["features"]
assert len(outlines) == 75, len(outlines)
assert (site / "api/outlines").stat().st_size < 1_000_000
print(f"Engine {settings['engine']}, data {settings['data']}, {len(outlines)} basins outlined.")
PY

step "A small model of every purpose and format"
for kind in "general hdf5" "general zarr" "emod3d emod3d" "sw4 sfile" "profiles csv"; do
    read -r purpose format <<< "$kind"
    check_site model "$site" "$work/models/$purpose-$format" --purpose "$purpose" --format "$format"
done
PYTHONPATH=$repo python - "$work/models" <<'PY'
import sys
from pathlib import Path

import h5py
import numpy as np

from nzcvm_webapp.nzcvm_webapp_backend import model_output
from nzcvm_webapp.nzcvm_webapp_backend.model_request import OUTPUT_NAMES

for folder in sorted(Path(sys.argv[1]).iterdir()):
    output_format = folder.name.split("-")[1]
    written = model_output.describe(folder / OUTPUT_NAMES[output_format], output_format)
    assert written.points > 0, folder
    assert (folder / "nzcvm.toml").read_text().count("./resources/dem.zarr") == 1, folder
    print(f"{folder.name}: {written.points} points, grids {written.grids}, {written.bytes} bytes")
with h5py.File(Path(sys.argv[1]) / "general-hdf5/model.h5") as model:
    for name in ("vp", "vs", "rho", "qp", "qs"):
        values = model[f"qualities/grid/{name}"][()]
        # 20 x 20 x 10 km at 400 m.
        assert values.shape == (51, 51, 26), (name, values.shape)
        assert np.isfinite(values).all() and values.min() > 0, name
    assert model["qualities/grid/vs"][()].min() >= 500.0
print("The general model has the right shape and only sensible values.")
PY

step "The same model from the engine, outside the image"
mkdir "$work/engine"
(
    # As a user would: in a folder that holds the release's data.
    cd -- "$data"
    uv run --quiet --no-project --python 3.13 \
        --with-requirements "$repo/nzcvm_webapp/nzcvm_webapp_backend/requirements.lock" \
        nzcvm generate "$work/models/general-hdf5/nzcvm.toml" "$work/engine/model.h5" \
        --format netcdf > "$work/engine/log" 2>&1
) || { tail -n 20 "$work/engine/log" >&2; fail "the engine failed"; }
check_site compare-models "$work/models/general-hdf5" "$work/engine"

step "The page, in Chrome"
python "$repo/tests/live/check_page.py" "$site"

step "A page of the release before, still open"
answer=$(post run-nzcvm/start '{"CALL_TYPE": "GENERATE_VELOCITY_MOD", "MODEL_VERSION": "2.09"}')
echo "$answer" | head -n 2
[[ "$answer" == 410$'\n'*"This page is out of date. Reload it."* ]] || fail "an old request is not told to reload"
mkdir "$work/old-page"
git -C "$repo" archive "${NZCVM_PREVIOUS_PAGE_COMMIT:-4008466}" index.html js css | tar -x -C "$work/old-page"
python "$repo/tests/live/check_page.py" "$site" --old-page "$work/old-page"

step "Thirteen requests at once"
sites='[{"longitude": 172.63, "latitude": -43.53, "site": "CHCH"}]'
profile="{\"purpose\": \"profiles\", \"depth_m\": 1000, \"spacing_z_m\": 10, \"sites\": $sites, \"basins\": true, \"min_vs\": 500, \"taper\": true, \"offshore\": true, \"averaging\": true, \"format\": \"csv\"}"
for number in {1..13}; do
    curl --silent --output "$work/start-$number" --write-out '%{http_code}\n' --json "$profile" "${site}api/runs" > "$work/status-$number" &
done
wait
statuses=$(cat "$work"/status-* | sort | uniq -c | tr -s ' \n' ' ')
echo "Answers: $statuses"
[[ "$statuses" == " 12 202 1 503 " ]] || fail "not twelve accepted and one refused"
grep -h "The site is busy. Try again in a few minutes." "$work"/start-* > /dev/null || fail "the refusal does not say why"
mapfile -t runs < <(grep -ohE '[0-9a-f-]{36}' "$work"/start-*)
# The first two need a moment to take their places.
for (( second = 0; second < 20; second++ )); do
    states=$(for run in "${runs[@]}"; do state_of "$run"; done | sort | uniq -c | tr -s ' \n' ' ')
    [[ "$states" != *running* || "$states" == *" 2 running"* ]] && [[ "$states" == *running* ]] && break
    sleep 1
done
echo "While they are generated: $states"
[[ "$states" == " 10 queued 2 running " ]] || fail "not two at a time with ten waiting"
for run in "${runs[@]}"; do
    wait_until_done "$run" 300
    curl --fail --silent --output "$work/one.zip" "${site}api/runs/$run/download"
    unzip -tqq "$work/one.zip"
done
echo "All twelve arrived."

step "How long models take"
for size in "90 20 400" "200 30 400"; do
    read -r extent depth spacing <<< "$size"
    run=$(start "$(general "$extent" "$depth" "$spacing")")
    began=$(date +%s.%N)
    wait_until_done "$run" 600
    points=$(docker exec "$backend" python -c "import json; print(json.load(open('/scratch/$run/expected.json'))['points'])")
    echo "TIMING $points points: $(echo "$(date +%s.%N) - $began" | bc | cut -c1-5) s"
done

step "A model just under the limit, over a slow connection"
large=$(general 300 32 400)
post api/preview "$large" | python -c '
import json, sys
status, answer = sys.stdin.read().split("\n", 1)
seen = json.loads(answer)
points, size, seconds = seen["points"], seen["bytes"], seen["seconds"]
assert status == "200" and 1.7e9 < size < 2e9, (status, size)
print(f"{points} points, {size / 1e9:.2f} GB, the page says about {seconds} s")'
run=$(start "$large")
began=$(date +%s.%N)
wait_until_done "$run" 900
points=$(docker exec "$backend" python -c "import json; print(json.load(open('/scratch/$run/expected.json'))['points'])")
echo "TIMING $points points: $(echo "$(date +%s.%N) - $began" | bc | cut -c1-5) s"
began=$SECONDS
curl --fail --silent --limit-rate 20m --output "$work/slow.zip" "${site}api/runs/$run/download" &
download=$!
sleep 15
stored=$(docker exec preview-nzcvm_webapp_frontend find /var/cache/nginx -type f | wc -l)
wait "$download" || fail "the slow download was cut off"
unzip -tqq "$work/slow.zip"
echo "$(stat -c %s "$work/slow.zip") bytes arrived in $(( SECONDS - began )) s; nginx stored $stored files meanwhile."
(( SECONDS - began > 20 && stored == 0 )) || fail "this did not test a slow download"
rm -- "$work/slow.zip"

step "A model over the limit"
answer=$(post api/runs "$(general 300 45 400)")
echo "$answer" | tail -n 2
[[ "$answer" == 400$'\n'*"The largest that this site generates is 2 GB"* ]] || fail "it is not refused"

step "A model deeper than the tomography"
answer=$(post api/preview "$(general 20 760 1000)")
echo "$answer" | tail -n 2
[[ "$answer" == 400$'\n'*"ends 750 km down"*'"field":"depth_km"'* ]] || fail "it is not refused"

engine_processes() {
    docker exec "$backend" python -c '
import os
import pathlib
for folder in sorted(pathlib.Path("/proc").glob("[0-9]*"), key=lambda path: int(path.name)):
    try:
        command = (folder / "cmdline").read_bytes()
    except OSError:
        continue
    mine = folder.name == str(os.getpid())  # this command names it too
    if not mine and b"bin/nzcvm\0generate" in command and b"timeout" not in command:
        print(folder.name)'
}

step "An engine that is killed, as when memory runs out"
run=$(start "$(general 300 30 400)")
for (( second = 0; second < 60; second++ )); do
    mapfile -t engine < <(engine_processes)
    (( ${#engine[@]} == 0 )) || break
    sleep 1
done
(( ${#engine[@]} >= 1 )) || fail "the engine did not start"
docker exec "$backend" sh -c "kill -9 ${engine[0]}"
sleep 5
[[ $(state_of "$run") == failed ]] || fail "the run is not reported as failed"
[[ -z $(engine_processes) ]] || fail "the engine left processes behind"
[[ ! -e "$work/scratch/$run/nzcvm_output" ]] || fail "the run's output is still there"
echo "The engine is gone, its output is removed, and the run is reported as failed."

step "Two hundred previews at once"
printf '%s' "$(general 200 30 400)" > "$work/preview.json"
began=$(date +%s.%N)
seq 200 | xargs -P 50 -I{} curl --silent --output /dev/null --write-out '%{http_code}\n' \
    --json @"$work/preview.json" "${site}api/preview" > "$work/previews" &
crowd=$!
slowest=0
for number in {1..10}; do
    took=$(curl --fail --silent --output /dev/null --write-out '%{time_total}' --max-time 5 "${site}api/settings") \
        || fail "the settings were not answered during the previews"
    slowest=$(echo "if ($took > $slowest) $took else $slowest" | bc)
    sleep 0.2
done
wait "$crowd"
took=$(echo "$(date +%s.%N) - $began" | bc | cut -c1-5)
answered=$(grep -c '^200$' "$work/previews" || true)
echo "$answered of 200 previews were answered in $took s; the settings took at most $slowest s meanwhile."
(( answered == 200 )) || fail "not every preview was answered"
(( $(echo "$took < 30 && $slowest < 2" | bc) )) || fail "the site was too slow"

if [[ -n "$keep" ]]; then cp -R -- "$work/models" "$keep"; fi
