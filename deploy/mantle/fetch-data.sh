#!/usr/bin/env bash
# Download the engine's data of one release of ucgmsim/nzcvm, check it against
# the checksums that are published with it, and unpack it. It needs no sudo.
set -euo pipefail

if (( $# != 2 )) || [[ ! "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Usage: $0 TAG DEST   (TAG is a release of ucgmsim/nzcvm, such as v2026.12.6)" >&2
    exit 2
fi
fetch_tag=$1
fetch_dest=$2
fetch_partial="$fetch_dest.partial"
fetch_url="${NZCVM_RELEASES_URL:-https://github.com/ucgmsim/nzcvm/releases/download}/$fetch_tag"

[[ ! -e "$fetch_dest" ]] || { echo "$fetch_dest already exists." >&2; exit 1; }
# This fails if another copy is under way, or was cut short, in the same place.
mkdir -- "$fetch_partial"
trap 'rm -rf -- "$fetch_partial"' EXIT

download() {
    curl --fail --silent --show-error --location --output "$fetch_partial/$1" "$fetch_url/$1" \
        || { echo "Could not download $1 from $fetch_url." >&2; exit 1; }
}

# The DEM, Vs30 and coastline are in "resources", the meshes in "models".
for fetch_kind in models resources; do
    fetch_zip="$fetch_kind-$fetch_tag.zip"
    download "$fetch_zip"
    download "$fetch_zip.sha256"
    (cd -- "$fetch_partial" && sha256sum --check --quiet "$fetch_zip.sha256") \
        || { echo "$fetch_zip does not match its published checksum." >&2; exit 1; }
    # A zip can name files anywhere, and links. This one may only fill its own
    # folder with plain files.
    python3 - "$fetch_partial/$fetch_zip" "$fetch_kind" "$fetch_partial" <<'UNPACK'
import stat
import sys
import zipfile
from pathlib import PurePosixPath

archive, kind, destination = sys.argv[1:]
with zipfile.ZipFile(archive) as opened:
    for entry in opened.infolist():
        parts = PurePosixPath(entry.filename).parts
        if not parts or parts[0] != kind or ".." in parts:
            sys.exit(f"{archive}: '{entry.filename}' is not inside {kind}/.")
        if stat.S_ISLNK(entry.external_attr >> 16):
            sys.exit(f"{archive}: '{entry.filename}' is a link.")
    opened.extractall(destination)
UNPACK
    rm -- "$fetch_partial/$fetch_zip" "$fetch_partial/$fetch_zip.sha256"
    [[ -d "$fetch_partial/$fetch_kind" ]] || { echo "$fetch_zip has no $fetch_kind folder." >&2; exit 1; }
done

mv -T -- "$fetch_partial" "$fetch_dest"
echo "Unpacked $(find "$fetch_dest" -type f | wc -l) files of release $fetch_tag in $fetch_dest"
