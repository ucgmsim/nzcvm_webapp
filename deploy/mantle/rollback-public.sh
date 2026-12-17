#!/usr/bin/env bash
# Return to the containers that ran before the move. Run with sudo on Mantle,
# or by install-public.sh when a switch fails. It can be run again at any time.
set -euo pipefail
[[ $(hostname -s) == mantle && $(id -u) == 0 ]] || {
    echo "Run this rollback with sudo on Mantle." >&2
    exit 1
}
rollback_release=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
rollback_unit="${NZCVM_WEBAPP_TEST_ROOT:-}/etc/systemd/system/nzcvm_webapp.service"
rollback_previous="$rollback_release/previous-nzcvm_webapp.service"
rollback_label=org.quakecore.nzcvm-webapp.service
rollback_docker=(sudo -u nzcvm_webapp docker --host unix:///run/user/1009/docker.sock)

[[ -f "$rollback_previous" ]] || { echo "There is no $rollback_previous to return to." >&2; exit 1; }
if cmp -s -- "$rollback_unit" "$rollback_release/nzcvm_webapp.service"; then
    rollback_unit_is_new=1
elif cmp -s -- "$rollback_unit" "$rollback_previous"; then
    rollback_unit_is_new=0
else
    echo "The installed nzcvm_webapp.service belongs to neither this release nor the one before it." >&2
    exit 1
fi

# Find the old containers. They are the ones without this service's label.
declare -A rollback_labels=()
rollback_list=$("${rollback_docker[@]}" container ls --all --format "{{.Names}} {{.Label \"$rollback_label\"}}")
while read -r name label; do
    [[ -z "$name" ]] || rollback_labels[$name]=${label:-none}
done <<< "$rollback_list"
rollback_renamed=()
rollback_new_exists=0
for name in nzcvm_webapp_backend nzcvm_webapp_frontend; do
    plain=${rollback_labels[$name]:-absent}
    kept=${rollback_labels[$name-pre-move]:-absent}
    if [[ "$kept" == none && "$plain" != none ]]; then
        rollback_renamed+=("$name")
    elif [[ "$kept" != absent || "$plain" != none ]]; then
        echo "Cannot tell which container is the old $name; nothing was changed." >&2
        exit 1
    fi
    [[ "$plain" == none || "$plain" == absent ]] || rollback_new_exists=1
done

if (( rollback_unit_is_new )); then
    # systemd must act on the new unit: the old one's stop uses the RAID.
    systemctl daemon-reload
    systemctl stop nzcvm_webapp.service
fi
if (( rollback_new_exists )); then
    sudo -u nzcvm_webapp "$rollback_release/container-service.sh" cleanup
fi
if (( rollback_unit_is_new )); then
    install -o root -g root -m 644 "$rollback_previous" "$rollback_unit"
fi
# Also when the file was already back: an earlier rollback may have stopped here.
systemctl daemon-reload
for name in "${rollback_renamed[@]}"; do
    "${rollback_docker[@]}" rename "$name-pre-move" "$name"
done
"${rollback_docker[@]}" update --restart=always nzcvm_webapp_backend nzcvm_webapp_frontend
"${rollback_docker[@]}" start nzcvm_webapp_backend
"${rollback_docker[@]}" start nzcvm_webapp_frontend

for (( attempt = 1; ; attempt++ )); do
    if curl --fail --silent --output /dev/null --max-time 10 http://127.0.0.1:8888/model-versions/list; then
        break
    fi
    (( attempt < 60 )) || { echo "The old containers were started, but the site does not answer." >&2; exit 1; }
    sleep 2
done
echo "The old containers are serving the site again, with their data on the failing RAID."
