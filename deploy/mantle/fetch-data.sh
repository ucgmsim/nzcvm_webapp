#!/usr/bin/env bash
# Make a fresh copy of nzcvm_data at one commit, with its LFS files and
# without .git. It needs no sudo.
set -euo pipefail

if (( $# != 2 )) || [[ ! "$1" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Usage: $0 COMMIT DEST   (COMMIT is the full 40-character SHA)" >&2
    exit 2
fi
fetch_commit=$1
fetch_dest=$2
fetch_partial="$fetch_dest.partial"
[[ ! -e "$fetch_dest" ]] || { echo "$fetch_dest already exists." >&2; exit 1; }
# This fails if another copy is under way, or was cut short, in the same place.
mkdir -- "$fetch_partial"
trap 'rm -rf -- "$fetch_partial"' EXIT

export GIT_LFS_SKIP_SMUDGE=1
git clone --quiet --no-checkout -- "${NZCVM_DATA_URL:-https://github.com/ucgmsim/nzcvm_data.git}" "$fetch_partial"
fetch_git=(git -C "$fetch_partial")
"${fetch_git[@]}" -c advice.detachedHead=false checkout --quiet "$fetch_commit"
if grep -qs 'filter=lfs' "$fetch_partial/.gitattributes"; then
    "${fetch_git[@]}" lfs install --local
    "${fetch_git[@]}" lfs pull
    "${fetch_git[@]}" lfs fsck
fi
rm -rf -- "$fetch_partial/.git"

# A pointer is a small text file that stands where the real one should be.
fetch_pointers=$(find "$fetch_partial" -type f -size -1024c \
    -exec grep -l '^version https://git-lfs' {} +) || true
[[ -z "$fetch_pointers" ]] || {
    printf 'These files are LFS pointers, not data:\n%s\n' "$fetch_pointers" >&2
    exit 1
}
mv -T -- "$fetch_partial" "$fetch_dest"
echo "Copied $(find "$fetch_dest" -type f | wc -l) files at $fetch_commit to $fetch_dest"
