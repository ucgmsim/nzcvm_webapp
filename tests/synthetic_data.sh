#!/usr/bin/env bash
# Build a small data folder for the engine from closed-form fields: a DEM, a
# Vs30 map, a coastline, a tomography model and two basins. These are the
# steps of `just synthetic` in ucgmsim/nzcvm, with the layout of a release's
# data. It needs the `nzcvm` command, and takes about 20 seconds.
set -euo pipefail

if (( $# != 1 )); then
    echo "Usage: $0 DEST" >&2
    exit 2
fi
synthetic_dest=$1
[[ ! -e "$synthetic_dest" ]] || { echo "$synthetic_dest already exists." >&2; exit 1; }
synthetic_work=$(mktemp -d)
trap 'rm -rf -- "$synthetic_work"' EXIT
synthetic_models="$synthetic_work/data/models"
synthetic_resources="$synthetic_work/data/resources"
mkdir -p -- "$synthetic_models" "$synthetic_resources"

nzcvm synthetic dem "$synthetic_work/dem.h5"
nzcvm surface convert "$synthetic_work/dem.h5" "$synthetic_resources/dem.zarr"
nzcvm synthetic vs30 "$synthetic_work/vs30.h5"
nzcvm surface convert "$synthetic_work/vs30.h5" "$synthetic_resources/vs30.zarr" --scalar-key vs30 --no-flip
nzcvm synthetic coastline "$synthetic_resources/coastline.wkb.gz"
nzcvm synthetic tomography "$synthetic_work/tomography.csv"
nzcvm tomography convert "$synthetic_work/tomography.csv" "$synthetic_models/ep2020.zarr"
nzcvm synthetic profile "$synthetic_work/profile.fd_modfile"
for basin in gully terrace; do
    nzcvm synthetic basin "$basin" "$synthetic_work"
    nzcvm basin main "$synthetic_work/${basin}_outline.geojson" \
        "$synthetic_work/dem.h5" "$synthetic_work/dem.h5" "$synthetic_work/${basin}_basement.h5" \
        --topography "$synthetic_resources/dem.zarr" --output "$synthetic_models/$basin.zarr" \
        --priority 1 --model "$synthetic_work/profile.fd_modfile"
done

mv -T -- "$synthetic_work/data" "$synthetic_dest"
echo "Built test data in $synthetic_dest"
