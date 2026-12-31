#!/bin/zsh
set -e
cd "$(dirname "$0")/.."
app="outputs/television/SparkLabTV.app"
if [[ $# -eq 0 && -x "$app/Contents/MacOS/SparkLabTV" ]]; then
  exec /usr/bin/open "$app"
fi
exec /bin/sh scripts/start-tv.sh "$@"
