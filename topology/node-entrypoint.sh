#!/bin/sh
# Runs at every container start: install the node's static routes, then start its service.
#   ROUTES="10.5.3.0/24 via 10.5.1.1;10.5.2.0/30 via 10.5.1.1"
set -e
if [ -n "$ROUTES" ]; then
    echo "$ROUTES" | tr ';' '\n' | while read -r route; do
        if [ -n "$route" ]; then
            # shellcheck disable=SC2086
            ip route replace $route
        fi
    done
fi
exec "$@"
