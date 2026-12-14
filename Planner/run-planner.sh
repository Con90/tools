#!/usr/bin/env bash
# Launches the Planner app from the folder this script lives in.
cd "$(dirname "$0")" || exit 1
if [ ! -x node_modules/.bin/electron ]; then
  echo "Planner isn't set up yet: run 'npm install' in $PWD (or ../install.sh)."
  read -r -p "Press Enter to close..."; exit 1
fi
exec ./node_modules/.bin/electron .
