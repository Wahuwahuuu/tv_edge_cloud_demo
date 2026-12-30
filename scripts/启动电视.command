#!/bin/zsh
set -e
cd "$(dirname "$0")/.."
app="outputs/television/光屿电视.app"
if [[ -x "$app/Contents/MacOS/Television" ]]; then
  exec /usr/bin/open "$app"
fi
exec /usr/bin/python3 -B -m tv_demo tv --open
