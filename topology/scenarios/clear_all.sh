#!/usr/bin/env bash
# Undo every scenario on every core link: delay, loss, bandwidth, link state.
# OWNER: Zainab Fatima.  Usage: sudo bash clear_all.sh
# Run it between experiment repeats so each run starts from the same network.
# The links are read from the topology JSON (env NR_TOPOLOGY, default isp11), and every
# delay and rate is restored to the value in that file (delay_ms, bw_mbps).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
source "$DIR/common.sh"
nr_require_root "$@"

links="$(nr_all_links)" || exit 1
for link in $links; do
  export NETRESCUE_LINK="$link"
  bash "$DIR/link_fail.sh" up
  bash "$DIR/delay.sh" clear
  bash "$DIR/loss.sh" clear
  bash "$DIR/bandwidth.sh" clear
done
