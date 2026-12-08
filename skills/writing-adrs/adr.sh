#!/bin/sh
# Run the writing-adrs tool from its uv-synced environment, building that first if needed.
#
#   sh adr.sh COMMAND [ARGS...]
#
# sync.sh works out where the environment lives, so no data directory is passed (ADR 039).
# Exits 3 where the environment cannot be built, apart from argparse's 2 for a bad flag and
# the tool's 1 for a refusal; otherwise exits with the tool's own code.
set -u

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd) || exit 1

if ! python=$(sh "$here/sync.sh" --if-needed </dev/null); then
    # sync.sh has already printed the specific cause on stderr.
    printf '%s\n' "Error: the writing-adrs tool could not build its environment: see the reason above (uv not on PATH, no network on its first run after a plugin update, or a misconfigured path)." >&2
    exit 3
fi
exec "$python" "$here/adr.py" "$@"
