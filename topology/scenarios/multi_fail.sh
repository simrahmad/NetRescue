#!/usr/bin/env bash
# Take several links down (or up) at once.  OWNER: Zainab Fatima
# Usage: sudo bash multi_fail.sh down | sudo bash multi_fail.sh up | bash multi_fail.sh status
#   Links: env NETRESCUE_LINKS, space separated (default "s4-s5 s5-s7": Denver - Kansas City
#   and Kansas City - Indianapolis, the multi_fail scenario of the study, which checks that
#   a reroute exists and is found when the whole Kansas City corridor is lost).
#   Every link is validated against the topology BEFORE anything is changed, so a typo
#   cannot leave the network half broken. Each link is switched by link_fail.sh, so the
#   output is one "EVENT <epoch> link_down|link_up <link> <ifaces>" line per link
#   (the same format as link_fail.sh; there is no extra summary line).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
source "$DIR/common.sh"

usage() { echo "Usage: sudo bash $0 down | up | status   (links: env NETRESCUE_LINKS, default 's4-s5 s5-s7')" >&2; exit 2; }
cmd="${1:-}"; [ -n "$cmd" ] || usage
case "$cmd" in down|up|status) ;; *) usage ;; esac

links="${NETRESCUE_LINKS:-s4-s5 s5-s7}"
[ -n "${links// /}" ] || nr_die "NETRESCUE_LINKS is empty"

for link in $links; do                       # validate everything first
  ( nr_link_ifaces "$link" ) || exit 1
done
[ "$cmd" = "status" ] || nr_require_root "$@"

for link in $links; do
  NETRESCUE_LINK="$link" bash "$DIR/link_fail.sh" "$cmd"
done
