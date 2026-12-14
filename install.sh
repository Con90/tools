#!/usr/bin/env bash
#
# install.sh — install the tools in this repo for the current user (Linux).
#
#   ./install.sh                 install everything
#   ./install.sh pubmed seal     install only the named tools: planner, pubmed, seal
#
# Each tool's dependencies stay inside its own folder and its launcher goes
# under ~/.local/share, so nothing needs sudo. If a system package is missing,
# the apt command to get it is printed and that tool is skipped; the others
# still install. Safe to re-run.
#
set -uo pipefail   # not -e: one tool failing shouldn't stop the others

cd "$(dirname "$0")"

declare -A status

install_pubmed() {
    if ! command -v python3 >/dev/null 2>&1; then
        status[pubmed]="skipped - needs Python 3:  sudo apt install python3 python3-venv"
    elif pubmed-scraper/install.sh; then
        status[pubmed]="installed"
    else
        status[pubmed]="FAILED - see the messages above"
    fi
}

install_planner() {
    if ! command -v npm >/dev/null 2>&1; then
        status[planner]="skipped - needs Node.js:  sudo apt install nodejs npm"
    elif (cd Planner && npm install --no-fund --no-audit && ./install-desktop.sh); then
        status[planner]="installed"
    else
        status[planner]="FAILED - see the messages above"
    fi
}

install_seal() {
    if ! python3 -c 'import cairo, gi; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk' \
            >/dev/null 2>&1; then
        status[seal]="skipped - needs GTK for Python:  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0"
    elif seal-pomodoro/install.sh; then
        status[seal]="installed"
    else
        status[seal]="FAILED - see the messages above"
    fi
}

targets=("$@")
[ ${#targets[@]} -eq 0 ] && targets=(pubmed planner seal)
for t in "${targets[@]}"; do
    case "$t" in
        pubmed|planner|seal) ;;
        *) echo "Unknown tool '$t'. Choose from: planner, pubmed, seal"; exit 2 ;;
    esac
done

for t in "${targets[@]}"; do
    echo
    echo "=== $t ==="
    "install_$t"
done

echo
echo "Summary"
all_ok=0
for t in "${targets[@]}"; do
    printf '  %-8s %s\n' "$t" "${status[$t]}"
    [ "${status[$t]}" = "installed" ] || all_ok=1
done
exit "$all_ok"
