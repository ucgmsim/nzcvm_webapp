#!/usr/bin/env bash
# Assemble one release's files, images and checksums, ready to copy to Mantle.
# The images come from this computer's Docker, where they were tested.
set -euo pipefail

if (( $# != 2 )) || [[ ! "$1" =~ ^[0-9]{8}$ ]]; then
    echo "Usage: $0 RELEASE_ID DEST" >&2
    exit 2
fi
bundle_id=$1
bundle_dest=$2
bundle_partial="$bundle_dest.partial"
bundle_source=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
bundle_release="$bundle_source/releases/$bundle_id"
[[ ! -e "$bundle_dest" ]] || { echo "$bundle_dest already exists." >&2; exit 1; }

# Every line that names a release must name this one.
bundle_paths=$(grep -o '/releases/[^/]*/' "$bundle_release/nzcvm_webapp.service" | sort -u)
[[ "$bundle_paths" == "/releases/$bundle_id/" ]] || {
    echo "nzcvm_webapp.service does not run release $bundle_id only." >&2
    exit 1
}
grep -qx "NZCVM_WEBAPP_RELEASE_ID=$bundle_id" "$bundle_release/deployment.env" || {
    echo "deployment.env does not describe release $bundle_id." >&2
    exit 1
}

source "$bundle_release/deployment.env"
bundle_images=("$NZCVM_WEBAPP_BACKEND_IMAGE_ID" "$NZCVM_WEBAPP_FRONTEND_IMAGE_ID")
for image in "${bundle_images[@]}"; do
    docker image inspect --format '{{.Id}}' "$image" > /dev/null || {
        echo "Image $image is not in this computer's Docker." >&2
        exit 1
    }
done

mkdir -- "$bundle_partial"
trap 'rm -rf -- "$bundle_partial"' EXIT
for filename in container-service.sh install-public.sh rollback-public.sh; do
    install -m 755 -- "$bundle_source/$filename" "$bundle_partial/$filename"
done
install -m 644 -- "$bundle_source/compose.yml" "$bundle_partial/compose.yml"
for filename in data.sha256 deployment.env nzcvm_webapp.service; do
    install -m 644 -- "$bundle_release/$filename" "$bundle_partial/$filename"
done
docker image save "${bundle_images[@]}" | gzip > "$bundle_partial/images.tar.gz"
bundle_sums=$(cd -- "$bundle_partial" && sha256sum -- *)
printf '%s\n' "$bundle_sums" > "$bundle_partial/SHA256SUMS"
mv -T -- "$bundle_partial" "$bundle_dest"
echo "Release $bundle_id is ready in $bundle_dest"
