#!/usr/bin/env bash
# Run a release's pinned images on this computer, with its real data, and check
# everything that a user relies on. It takes about eight minutes.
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

clean_up() {
    local status=$?
    trap - EXIT
    set +e
    (( status == 0 )) || docker logs --tail 40 preview-nzcvm_webapp_backend >&2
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
    uv run --quiet --no-project --with-requirements "$repo/nzcvm_webapp/nzcvm_webapp_backend/requirements.lock" \
        --with playwright python "$@"
}
check_site() { python "$repo/tests/live/check_site.py" "$@"; }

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

step "The list and the outlines"
check_site save "$site" "$work/site"
python - "$work/site" <<'PY'
import json
import os
import sys
from pathlib import Path

site = Path(sys.argv[1])
models = json.loads((site / "model-versions/list").read_text())["model_versions"]
expected = os.environ["NZCVM_WEBAPP_MODEL_VERSIONS"].split()
assert [model["version"] for model in models] == expected, models
for model in models:
    outlines = json.loads((site / "geojson" / model["geojson_file"]).read_text())
    count = len(outlines["features"])
    assert bool(count) == (model["version"] != "2p09_no_basin"), (model, count)
    print(f"{model['display_version']}: {count} outlines")
PY
log=$(docker logs preview-nzcvm_webapp_backend 2>&1)
grep "is left out" <<< "$log" || true
[[ $(grep -c "is left out" <<< "$log") == 1 && "$log" == *"3p01_EP2025 is left out"* ]] \
    || fail "other versions than 3.01 EP2025 were left out"
! grep "Could not find GeoJSON" <<< "$log" || fail "a basin has no outline"

step "A small model of every version"
for version in $NZCVM_WEBAPP_MODEL_VERSIONS; do
    check_site model "$site" "$work/models/$version" --version "$version"
done
python - "$work/models" <<'PY'
import sys
from pathlib import Path

import h5py
import numpy as np

for path in sorted(Path(sys.argv[1]).glob("*/velocity_model.h5")):
    with h5py.File(path) as model:
        for name in ("vp", "vs", "rho", "inbasin"):
            values = model[f"properties/{name}"][()]
            # 25 levels, and the one that the engine adds for EMOD3D.
            assert values.shape == (26, 50, 50), (path, name, values.shape)
            assert np.isfinite(values).all(), (path, name)
            assert name == "inbasin" or values.min() > 0, (path, name)
        # The engine gives each cell the number of its basin, or -1.
        basins = np.count_nonzero(model["properties/inbasin"][()] >= 0)
        assert (basins == 0) == (path.parent.name == "2p09_no_basin"), (path, basins)
print("Every model has the right shape and only sensible values.")
PY

step "The same model from the engine, outside the image"
mkdir "$work/engine"
(
    cd -- "$work/engine"
    uv run --quiet --no-project --with-requirements "$repo/nzcvm_webapp/nzcvm_webapp_backend/requirements.lock" \
        generate_3d_model "$work/models/2p09/nzcvm.cfg" --out-dir "$work/engine/out" \
        --output-format HDF5 --np 2 --nzcvm-data-root "$data" > "$work/engine/log" 2>&1
) || { tail -n 20 "$work/engine/log" >&2; fail "the engine failed"; }
check_site compare-models "$work/models/2p09" "$work/engine/out"
echo "3.01 EP2020 has the same definition as 2.09:"
check_site compare-models "$work/models/2p09" "$work/models/3p01_EP2020"

step "The page, in Chrome"
python "$repo/tests/live/check_page.py" "$site"

step "Three models at once"
runs=()
for number in 1 2 3; do
    runs+=("$(curl --fail --silent --json @"$repo/tests/live/small_model.json" "${site}run-nzcvm/start" | grep -oE '[0-9a-f-]{36}')")
done
sleep 3
states=$(for run in "${runs[@]}"; do curl --fail --silent "${site}run-nzcvm/$run"; done | grep -oE 'queued|running' | sort | tr '\n' ' ')
echo "While they are generated: $states"
[[ "$states" == "queued running running " ]] || fail "not two at a time"
for run in "${runs[@]}"; do
    until [[ $(curl --fail --silent "${site}run-nzcvm/$run") == *done* ]]; do
        [[ $(curl --silent "${site}run-nzcvm/$run") != *failed* ]] || fail "a run failed"
        sleep 1
    done
    curl --fail --silent --output "$work/three.zip" "${site}run-nzcvm/$run/download"
    unzip -tqq "$work/three.zip"
done
echo "All three arrived."

step "A request from an old page"
curl --fail --silent --json @"$repo/tests/live/small_model.json" --output "$work/old.zip" "${site}run-nzcvm"
unzip -tqq "$work/old.zip" && echo "It is answered with the model."

step "A larger model, over a slow connection"
run=$(sed 's/"EXTENT_X": 20/"EXTENT_X": 90/; s/"EXTENT_Y": 20/"EXTENT_Y": 90/; s/"EXTENT_ZMAX": 10.0/"EXTENT_ZMAX": 20.0/' \
    "$repo/tests/live/small_model.json" | curl --fail --silent --json @- "${site}run-nzcvm/start" | grep -oE '[0-9a-f-]{36}')
began=$SECONDS
until [[ $(curl --fail --silent "${site}run-nzcvm/$run") == *done* ]]; do
    (( SECONDS - began < 600 )) || fail "it is not done after ten minutes"
    sleep 1
done
echo "2.5 million points took $(( SECONDS - began )) s."
began=$SECONDS
curl --fail --silent --limit-rate 150k --output "$work/slow.zip" "${site}run-nzcvm/$run/download" &
download=$!
sleep 20
stored=$(docker exec preview-nzcvm_webapp_frontend find /var/cache/nginx -type f | wc -l)
wait "$download" || fail "the slow download was cut off"
unzip -tqq "$work/slow.zip"
echo "$(stat -c %s "$work/slow.zip") bytes arrived in $(( SECONDS - began )) s; nginx stored $stored files meanwhile."
(( SECONDS - began > 120 && stored == 0 )) || fail "this did not test a slow download"

engine_processes() {  # Their IDs, the engine's own first
    docker exec preview-nzcvm_webapp_backend python -c '
import os
import pathlib
for folder in sorted(pathlib.Path("/proc").glob("[0-9]*"), key=lambda path: int(path.name)):
    try:
        command = (folder / "cmdline").read_bytes()
    except OSError:
        continue
    mine = folder.name == str(os.getpid())  # this command names them too
    if not mine and (b"bin/generate_3d_model" in command or b"multiprocessing" in command):
        print(folder.name)'
}
large_run() {
    sed 's/"EXTENT_X": 20/"EXTENT_X": 90/; s/"EXTENT_Y": 20/"EXTENT_Y": 90/' \
        "$repo/tests/live/small_model.json" \
        | curl --fail --silent --json @- "${site}run-nzcvm/start" | grep -oE '[0-9a-f-]{36}'
}

step "An engine that is killed, as when memory runs out"
run=$(large_run)
for (( second = 0; second < 60; second++ )); do
    mapfile -t engine < <(engine_processes)
    # Itself, two workers, the writer and a resource tracker.
    (( ${#engine[@]} < 5 )) || break
    sleep 1
done
(( ${#engine[@]} >= 5 )) || fail "the engine did not start its processes"
docker exec preview-nzcvm_webapp_backend sh -c "kill -9 ${engine[0]}"
sleep 5
[[ $(curl --fail --silent "${site}run-nzcvm/$run") == *failed* ]] || fail "the run is not reported as failed"
[[ -z $(engine_processes) ]] || fail "the engine left processes behind"
echo "All ${#engine[@]} of its processes are gone, and the run is reported as failed."

step "A crowd of requests from old pages, whose senders give up"
for number in {1..20}; do
    curl --silent --max-time 5 --output /dev/null --json @"$repo/tests/live/small_model.json" "${site}run-nzcvm" &
done
for pid in $(jobs -p); do wait "$pid" || true; done
for number in {1..40}; do
    curl --fail --silent --max-time 2 --output /dev/null "${site}model-versions/list" \
        || fail "request $number of 40 was not answered"
done
echo "All 40 requests of other users were answered meanwhile."

if [[ -n "$keep" ]]; then cp -R -- "$work/models" "$keep"; fi
