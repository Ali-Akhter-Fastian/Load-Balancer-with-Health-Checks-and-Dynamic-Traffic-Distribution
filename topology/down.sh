#!/usr/bin/env bash
# Remove all containers and networks of the topology.
set -euo pipefail
source "$(dirname "$0")/common.sh"

quiet=false
[ "${1:-}" = "--quiet" ] && quiet=true

containers=$(docker ps -aq --filter "label=$LABEL")
if [ -n "$containers" ]; then
    # shellcheck disable=SC2086
    docker rm -f $containers >/dev/null
fi
networks=$(docker network ls -q --filter "label=$LABEL")
if [ -n "$networks" ]; then
    # shellcheck disable=SC2086
    docker network rm $networks >/dev/null
fi
$quiet || ok "topology removed"
