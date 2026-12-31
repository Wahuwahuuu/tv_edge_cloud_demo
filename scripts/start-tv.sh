#!/bin/sh
# Run from a checkout or an extracted portable folder, including paths with spaces.
set -eu
cd "$(dirname "$0")/.."
if ! command -v python3 >/dev/null 2>&1 ||
   ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
    printf '%s\n' 'SparkLabTV requires Python 3.9+ on PATH (python3).' >&2
    exit 1
fi
if [ "$#" -eq 0 ]; then set -- --desktop; fi
exec python3 -B -X utf8 -m tv_demo tv "$@"
