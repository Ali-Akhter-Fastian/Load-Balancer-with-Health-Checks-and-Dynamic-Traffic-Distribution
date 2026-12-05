# Shared settings for the topology scripts (sourced, not executed).
# shellcheck shell=bash

TOPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$TOPO_DIR/.." && pwd)"

IMAGE="cnlb-node:latest"
LABEL="cnlb.project=cs3001-p5"

# Host ports (only bound to 127.0.0.1) for the dashboard and the two load balancers.
LB_PORT="${LB_PORT:-8080}"
LB_ADMIN_PORT="${LB_ADMIN_PORT:-8081}"
HAPROXY_PORT="${HAPROXY_PORT:-8090}"
HAPROXY_STATS_PORT="${HAPROXY_STATS_PORT:-8404}"

NODES="r1 r2 b1 b2 b3 lb haproxy client"

c_bold=$'\e[1m'; c_green=$'\e[32m'; c_red=$'\e[31m'; c_dim=$'\e[2m'; c_off=$'\e[0m'
step() { echo "${c_bold}==> $*${c_off}"; }
ok()   { echo "  ${c_green}✓${c_off} $*"; }
fail() { echo "  ${c_red}✗${c_off} $*" >&2; }

# --network argument that also names the interface inside the container.
attach() { echo "name=$1,ip=$2,driver-opt=com.docker.network.endpoint.ifname=$3"; }

require_running() {
    if ! docker inspect -f '{{.State.Running}}' cnlb-r1 >/dev/null 2>&1; then
        fail "topology is not running - start it with: ./topology/up.sh"
        exit 1
    fi
}
